"""Tests for Responses handler execution callables and flow entry points."""

import pytest
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pytest_mock import MockerFixture

from agent.execution.accumulator import TurnAccumulator
from conversations.agent_history.models import ResolvedAgentRun
from responses.handler.execute import (
    non_streaming_response,
    start_run,
    stream_kwargs,
    stream_response,
    stream_trailer,
)
from responses.prompt.types import ResponsesAgentRunInput
from tests.unit.agent.execution.helpers import make_run
from tests.unit.responses.handler.helpers import make_prepared, make_response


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
