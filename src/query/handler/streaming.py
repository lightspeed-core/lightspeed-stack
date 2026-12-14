"""``/v1/streaming_query`` agent run: SSE execution and stream interrupts."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi.responses import StreamingResponse
from pydantic_ai import CancellationToken
from pydantic_ai.ui import NativeEvent

from agent.execution.accumulator import TurnAccumulator
from agent.execution.execute import stream_agent_run
from agent.execution.lifecycle import create_agent_run
from agent.execution.observe import observe_turn
from constants import MEDIA_TYPE_EVENT_STREAM
from query.handler.common import native_events
from query.handler.common import projector_state as _projector_state
from query.handler.finalize import finalize_run
from query.handler.outcome import on_run_error, on_run_success
from query.handler.types import PreparedQueryRun, QueryAgentRun
from query.projector import QueryEventStream
from utils.stream_interrupts import deregister_stream, register_stream


def register_interrupt(prepared: PreparedQueryRun) -> None:
    """Register this streaming run with the stream-interrupt API."""
    token = CancellationToken()
    prepared.cancellation_token = token
    user_id, _, _, _ = prepared.auth
    register_stream(
        prepared.request_id,
        user_id,
        token,
        prepared.client_conversation_id,
    )


async def start_streaming_query(
    prepared: PreparedQueryRun, accumulator: TurnAccumulator
) -> QueryAgentRun:
    """Create the agent, streaming projector, and inference span."""
    projector = QueryEventStream(
        request_id=prepared.request_id,
        model_id=prepared.settings.model_id,
        media_type=prepared.media_type,
        endpoint_path=prepared.endpoint_path,
        state=_projector_state(prepared),
        run_deps=accumulator.deps,
        available_quotas=prepared.available_quotas,
    )
    return await create_agent_run(prepared, projector, accumulator)


async def observe_streaming_query(
    prepared: PreparedQueryRun,
    run: QueryAgentRun,
    events: AsyncIterator[NativeEvent],
) -> AsyncIterator[NativeEvent]:
    """Observe the native stream with interrupt registration for its lifetime."""
    register_interrupt(prepared)
    try:
        async for event in observe_turn(prepared, run, events):
            yield event
    finally:
        deregister_stream(prepared.request_id)


async def _noop_trailer(
    _prepared: PreparedQueryRun, _run: QueryAgentRun
) -> AsyncIterator[str]:
    """Streaming query closes in the projector; nothing to append after finalize."""
    return
    yield  # pragma: no cover


async def stream_response(prepared: PreparedQueryRun) -> StreamingResponse:
    """Run the agent and stream query SSE events.

    Returns:
        Streaming HTTP response with query SSE events.

    """
    return await stream_agent_run(
        prepared,
        start=start_streaming_query,
        native_events=native_events,
        observe=observe_streaming_query,
        trailer=_noop_trailer,
        finalize=finalize_run,
        on_error=on_run_error,
        on_success=on_run_success,
        media_type=prepared.media_type or MEDIA_TYPE_EVENT_STREAM,
    )
