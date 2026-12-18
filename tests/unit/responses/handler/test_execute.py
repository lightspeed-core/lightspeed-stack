"""Tests for Responses handler execution callables and flow entry points."""

import asyncio
from typing import Any, Optional

import pytest
from pydantic_ai import CancellationToken
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pytest_mock import MockerFixture

from agent.execution.accumulator import TurnAccumulator
from conversations.agent_history.models import ResolvedAgentRun
from responses.handler.execute import (
    non_streaming_response,
    observe_streaming_turn,
    start_run,
    stream_kwargs,
    stream_response,
    stream_trailer,
)
from responses.prompt.types import ResponsesAgentRunInput
from tests.unit.agent.execution.helpers import make_run
from tests.unit.responses.handler.helpers import (
    MOCK_AUTH,
    make_prepared,
    make_projected_run,
    make_response,
)
from utils.stream_interrupts import (
    CancelStreamResult,
    StreamInterruptRegistry,
    register_stream,
)


def test_stream_kwargs_joins_history_and_catalog_prompt(
    mocker: MockerFixture,
) -> None:
    """Persisted history comes before this request; catalog prompt is instructions."""
    prepared = make_prepared()
    persisted = ModelRequest(parts=[UserPromptPart(content="old")])
    current = ModelRequest(parts=[UserPromptPart(content="new")])
    prepared.resolved = ResolvedAgentRun(
        message_history=[persisted],
        conversation_id="conv_test-id",
        run_id="resp_test",
    )
    prepared.run_input = ResponsesAgentRunInput(
        prompt="hello",
        message_history=[current],
        deferred_tool_results=None,
    )
    prepared.rendered_prompt = "catalog prompt text"
    run = make_run(mocker, prepared)

    kwargs = stream_kwargs(prepared, run)

    assert kwargs.get("message_history") == [persisted, current]
    assert kwargs.get("conversation_id") == "conv_test-id"
    assert kwargs.get("run_id") == "resp_test"
    assert kwargs.get("deps") is run.accumulator.deps
    assert kwargs.get("instructions") == "catalog prompt text"


@pytest.mark.asyncio
async def test_start_run_builds_openresponses_projector(
    mocker: MockerFixture,
) -> None:
    """start_run creates the agent run with the OpenResponses projector."""
    prepared = make_prepared()
    accumulator = TurnAccumulator.from_prepared(prepared)
    expected = object()
    projector = object()
    mocker.patch(
        "responses.handler.execute.build_projector",
        return_value=projector,
    )
    create = mocker.patch(
        "responses.handler.execute.create_agent_run",
        new=mocker.AsyncMock(return_value=expected),
    )

    result = await start_run(prepared, accumulator)

    assert result is expected
    create.assert_awaited_once_with(prepared, projector, accumulator)


@pytest.mark.asyncio
async def test_stream_trailer_yields_done_chunk(mocker: MockerFixture) -> None:
    """Streaming Responses bodies end with the SSE done marker."""
    prepared = make_prepared()
    chunks = [
        chunk async for chunk in stream_trailer(prepared, make_run(mocker, prepared))
    ]
    assert chunks == ["data: [DONE]\n\n"]


@pytest.mark.asyncio
async def test_non_streaming_returns_run_agent_result(
    mocker: MockerFixture,
) -> None:
    """Non-streaming Responses runs go through the shared agent runner."""
    prepared = make_prepared()
    expected = make_response()
    run_agent = mocker.patch(
        "responses.handler.execute.run_agent",
        new=mocker.AsyncMock(return_value=expected),
    )

    assert await non_streaming_response(prepared) is expected
    run_agent.assert_awaited_once()
    assert run_agent.call_args.args[0] is prepared


@pytest.mark.asyncio
async def test_stream_returns_sse_response(mocker: MockerFixture) -> None:
    """Streaming Responses runs go through the shared SSE runner."""
    prepared = make_prepared()
    expected = object()
    stream_agent_run = mocker.patch(
        "responses.handler.execute.stream_agent_run",
        new=mocker.AsyncMock(return_value=expected),
    )

    assert await stream_response(prepared) is expected
    stream_agent_run.assert_awaited_once()
    assert stream_agent_run.call_args.args[0] is prepared
    assert stream_agent_run.call_args.kwargs["media_type"] == "text/event-stream"
    assert stream_agent_run.call_args.kwargs["trailer"] is stream_trailer


@pytest.mark.asyncio
async def test_stream_kwargs_carry_the_cancellation_token_when_set(
    mocker: MockerFixture,
) -> None:
    """A streaming run passes its token to run_stream_events; stream: false passes None."""
    token = CancellationToken()
    with_token = make_prepared(stream=True, cancellation_token=token)
    without = make_prepared()
    run = make_projected_run(mocker, with_token)

    assert stream_kwargs(with_token, run)["cancellation_token"] is token
    assert (
        stream_kwargs(without, make_projected_run(mocker, without))[
            "cancellation_token"
        ]
        is None
    )


@pytest.mark.asyncio
async def test_stream_uses_the_deregistering_observer(mocker: MockerFixture) -> None:
    """The streaming runner observes through the wrapper that deregisters the run."""
    prepared = make_prepared(stream=True)
    stream_agent_run = mocker.patch(
        "responses.handler.execute.stream_agent_run",
        new=mocker.AsyncMock(return_value=object()),
    )

    await stream_response(prepared)

    assert stream_agent_run.call_args.kwargs["observe"] is observe_streaming_turn


async def _events_then(items: list[Any], error: Optional[BaseException]) -> Any:
    """Yield *items*, then raise *error* when given."""
    for item in items:
        yield item
    if error is not None:
        raise error


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ending",
    [None, RunCancelled("cancelled"), RuntimeError("boom")],
    ids=["success", "cancelled", "error"],
)
async def test_streaming_observer_deregisters_however_the_run_ends(
    mocker: MockerFixture, ending: Optional[BaseException]
) -> None:
    """The registry entry goes when the native iterator ends: success, cancel or error."""
    prepared = make_prepared(stream=True, cancellation_token=CancellationToken())
    run = make_projected_run(mocker, prepared)
    deregister = mocker.patch("responses.handler.execute.deregister_stream")
    mocker.patch(
        "responses.handler.execute.observe_turn", side_effect=lambda _p, _r, ev: ev
    )

    async def consume() -> list[Any]:
        return [
            e
            async for e in observe_streaming_turn(
                prepared, run, _events_then(["e"], ending)
            )
        ]

    if ending is None:
        assert await consume() == ["e"]
    else:
        with pytest.raises(type(ending)):
            await consume()
    deregister.assert_called_once_with(prepared.resolved.run_id)


@pytest.mark.asyncio
async def test_streaming_observer_without_a_token_deregisters_nothing(
    mocker: MockerFixture,
) -> None:
    """A run that was never registered is not deregistered."""
    prepared = make_prepared()
    run = make_projected_run(mocker, prepared)
    deregister = mocker.patch("responses.handler.execute.deregister_stream")
    mocker.patch(
        "responses.handler.execute.observe_turn", side_effect=lambda _p, _r, ev: ev
    )

    assert [
        e
        async for e in observe_streaming_turn(prepared, run, _events_then(["e"], None))
    ] == ["e"]
    deregister.assert_not_called()


@pytest.mark.asyncio
async def test_interrupt_round_trip_through_the_registry(mocker: MockerFixture) -> None:
    """Register, interrupt mid-stream, the run ends cancelled, the entry is gone.

    The registry is the real one: an interrupt for the response id cancels
    the token the stream waits on; after the stream ends a second interrupt
    finds nothing, and another user's interrupt is refused.
    """
    registry = StreamInterruptRegistry()
    token = CancellationToken()
    prepared = make_prepared(stream=True, cancellation_token=token)
    registry.deregister_stream(prepared.resolved.run_id)
    run = make_projected_run(mocker, prepared)
    mocker.patch(
        "responses.handler.execute.observe_turn", side_effect=lambda _p, _r, ev: ev
    )
    register_stream(
        prepared.resolved.run_id, MOCK_AUTH[0], token, prepared.resolved.conversation_id
    )

    async def native() -> Any:
        yield "first"
        while not token.cancelled:
            await asyncio.sleep(0.01)
        raise RunCancelled("cancelled")

    seen: list[Any] = []

    async def consume() -> None:
        async for event in observe_streaming_turn(prepared, run, native()):
            seen.append(event)

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0.02)
    assert (
        registry.cancel_stream(prepared.resolved.run_id, "someone-else")
        == CancelStreamResult.FORBIDDEN
    )
    assert (
        registry.cancel_stream(prepared.resolved.run_id, MOCK_AUTH[0])
        == CancelStreamResult.CANCELLED
    )
    with pytest.raises(RunCancelled):
        await asyncio.wait_for(consumer, timeout=2)
    assert seen == ["first"]
    assert (
        registry.cancel_stream(prepared.resolved.run_id, MOCK_AUTH[0])
        == CancelStreamResult.NOT_FOUND
    )
