"""Run a prepared Responses request through the shared agent execution flow."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi.responses import StreamingResponse
from pydantic_ai.ui import NativeEvent

from agent.execution.accumulator import TurnAccumulator
from agent.execution.execute import run_agent, stream_agent_run
from agent.execution.lifecycle import create_agent_run
from agent.execution.observe import observe_turn
from agent.execution.prepared import AgentStreamKwargs
from agent.execution.stream import iter_native_agent_events
from responses.handler.envelope import build_projector
from responses.handler.finalize import finalize_run
from responses.handler.outcome import on_run_error, on_run_success
from responses.handler.types import PreparedResponsesRun, ResponsesAgentRun
from responses.models import ResponseObject

_DONE_CHUNK = "data: [DONE]\n\n"


def stream_kwargs(
    prepared: PreparedResponsesRun, run: ResponsesAgentRun
) -> AgentStreamKwargs:
    """Build keyword arguments for the agent event stream call.

    Returns:
        Merged history, run ids, deps, limits, and optional catalog instructions.

    """
    return {
        "message_history": [
            *prepared.resolved.message_history,
            *prepared.run_input.message_history,
        ],
        "deferred_tool_results": prepared.run_input.deferred_tool_results,
        "conversation_id": prepared.resolved.conversation_id,
        "run_id": prepared.resolved.run_id,
        "deps": run.accumulator.deps,
        "usage_limits": prepared.settings.model_settings.to_usage_limits(),
        "instructions": prepared.rendered_prompt,
    }


async def start_run(
    prepared: PreparedResponsesRun, accumulator: TurnAccumulator
) -> ResponsesAgentRun:
    """Create the agent, OpenResponses projector, and inference span."""
    return await create_agent_run(prepared, build_projector(prepared), accumulator)


def native_events(
    prepared: PreparedResponsesRun, run: ResponsesAgentRun
) -> AsyncIterator[NativeEvent]:
    """Produce native pydantic-ai events for the in-flight Responses run."""
    return iter_native_agent_events(
        prepared,
        run,
        prepared.run_input.prompt,
        stream_kwargs(prepared, run),
    )


async def stream_trailer(
    _prepared: PreparedResponsesRun, _run: ResponsesAgentRun
) -> AsyncIterator[str]:
    """Yield the SSE done marker after finalize."""
    yield _DONE_CHUNK


async def stream_response(prepared: PreparedResponsesRun) -> StreamingResponse:
    """Run the agent and stream OpenResponses events as SSE.

    Returns:
        Streaming HTTP response ending with a done chunk.

    """
    return await stream_agent_run(
        prepared,
        start=start_run,
        native_events=native_events,
        observe=observe_turn,
        finalize=finalize_run,
        trailer=stream_trailer,
        on_error=on_run_error,
        on_success=on_run_success,
        media_type="text/event-stream",
    )


async def non_streaming_response(prepared: PreparedResponsesRun) -> ResponseObject:
    """Run the agent and return the completed OpenResponses body.

    Returns:
        Final OpenResponses response after the event stream drains.

    """
    return await run_agent(
        prepared,
        start=start_run,
        native_events=native_events,
        observe=observe_turn,
        finalize=finalize_run,
        on_error=on_run_error,
        on_success=on_run_success,
    )
