"""Tests for streaming query handler execution."""

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import cast

import pytest
from pytest_mock import MockerFixture

from agent.execution.accumulator import TurnAccumulator
from constants import ENDPOINT_PATH_STREAMING_QUERY
from query.handler.outcome import on_run_error, on_run_success
from query.handler.streaming import (
    _noop_trailer,
    observe_streaming_query,
    register_interrupt,
    start_streaming_query,
    stream_response,
)
from query.handler.types import QueryAgentRun
from tests.unit.agent.execution.helpers import make_run
from tests.unit.query.handler.helpers import make_prepared


@pytest.mark.asyncio
async def test_start_streaming_query_creates_streaming_run(
    mocker: MockerFixture,
) -> None:
    """start_streaming_query builds the streaming projector and agent run."""
    prepared = make_prepared(endpoint_path=ENDPOINT_PATH_STREAMING_QUERY)
    accumulator = TurnAccumulator.from_prepared(prepared)
    expected = object()
    projector = object()
    mocker.patch(
        "query.handler.common.configuration",
        SimpleNamespace(rag_id_mapping={}),
    )
    mocker.patch(
        "query.handler.streaming.QueryEventStream",
        return_value=projector,
    )
    create = mocker.patch(
        "query.handler.streaming.create_agent_run",
        new=mocker.AsyncMock(return_value=expected),
    )

    result = await start_streaming_query(prepared, accumulator)

    assert result is expected
    create.assert_awaited_once_with(prepared, projector, accumulator)
    assert prepared.cancellation_token is None


def test_register_interrupt_sets_token_and_registers(mocker: MockerFixture) -> None:
    """register_interrupt stores the token on prepared and registers the stream."""
    prepared = make_prepared(endpoint_path=ENDPOINT_PATH_STREAMING_QUERY)
    register = mocker.patch("query.handler.streaming.register_stream")

    register_interrupt(prepared)

    assert prepared.cancellation_token is not None
    register.assert_called_once_with(
        prepared.request_id,
        prepared.auth[0],
        prepared.cancellation_token,
        prepared.client_conversation_id,
    )


@pytest.mark.asyncio
async def test_stream_returns_sse_response(mocker: MockerFixture) -> None:
    """Streaming query runs go through the shared SSE runner."""
    prepared = make_prepared(endpoint_path=ENDPOINT_PATH_STREAMING_QUERY)
    expected = object()
    stream_agent_run = mocker.patch(
        "query.handler.streaming.stream_agent_run",
        new=mocker.AsyncMock(return_value=expected),
    )

    assert await stream_response(prepared) is expected
    stream_agent_run.assert_awaited_once()
    assert stream_agent_run.call_args.args[0] is prepared
    assert stream_agent_run.call_args.kwargs["start"] is start_streaming_query
    assert stream_agent_run.call_args.kwargs["observe"] is observe_streaming_query
    assert stream_agent_run.call_args.kwargs["trailer"] is _noop_trailer
    assert stream_agent_run.call_args.kwargs["on_success"] is on_run_success
    assert stream_agent_run.call_args.kwargs["on_error"] is on_run_error


@pytest.mark.asyncio
async def test_observe_streaming_query_deregisters_when_native_exhausted(
    mocker: MockerFixture,
) -> None:
    """Interrupt registry is cleared once the native pydantic-ai stream ends."""
    prepared = make_prepared(endpoint_path=ENDPOINT_PATH_STREAMING_QUERY)
    run = make_run(mocker, prepared)
    register = mocker.patch("query.handler.streaming.register_interrupt")
    deregister = mocker.patch("query.handler.streaming.deregister_stream")

    async def native() -> AsyncIterator[object]:
        yield object()

    observed = [
        event
        async for event in observe_streaming_query(
            prepared, cast(QueryAgentRun, run), native()  # type: ignore[arg-type]
        )
    ]

    assert len(observed) == 1
    register.assert_called_once_with(prepared)
    deregister.assert_called_once_with(prepared.request_id)


@pytest.mark.asyncio
async def test_observe_streaming_query_deregisters_when_native_raises(
    mocker: MockerFixture,
) -> None:
    """Interrupt registry is cleared even when the native stream fails."""
    prepared = make_prepared(endpoint_path=ENDPOINT_PATH_STREAMING_QUERY)
    run = make_run(mocker, prepared)
    mocker.patch("query.handler.streaming.register_interrupt")
    deregister = mocker.patch("query.handler.streaming.deregister_stream")

    async def native() -> AsyncIterator[object]:
        yield object()
        raise RuntimeError("native failed")

    with pytest.raises(RuntimeError, match="native failed"):
        async for _ in observe_streaming_query(
            prepared, cast(QueryAgentRun, run), native()  # type: ignore[arg-type]
        ):
            pass

    deregister.assert_called_once_with(prepared.request_id)


@pytest.mark.asyncio
async def test_noop_trailer_yields_nothing() -> None:
    """The streaming handler trailer does not append post-finalize SSE chunks."""
    prepared = make_prepared()
    run = cast(QueryAgentRun, object())
    chunks = [chunk async for chunk in _noop_trailer(prepared, run)]
    assert chunks == []
