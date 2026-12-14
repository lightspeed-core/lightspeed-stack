"""Generic non-streaming and streaming agent run flows."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import TypeVar

from fastapi.responses import StreamingResponse
from pydantic_ai.ui import NativeEvent

from agent.execution.accumulator import TurnAccumulator
from agent.execution.lifecycle import end_inference_span
from agent.execution.prepared import AgentRun, PreparedRun
from agent.execution.projector import AgentEventProjector
from utils.otel_tracing import SpanEvents, add_span_event

PreparedT = TypeVar("PreparedT", bound=PreparedRun)
ProjectorT = TypeVar("ProjectorT", bound=AgentEventProjector)
ResultT = TypeVar("ResultT")

type StartRun[PreparedT: PreparedRun, ProjectorT: AgentEventProjector] = Callable[
    [PreparedT, TurnAccumulator], Awaitable[AgentRun[ProjectorT]]
]
"""Build the agent run handle and product projector."""

type NativeEvents[PreparedT: PreparedRun, ProjectorT: AgentEventProjector] = Callable[
    [PreparedT, AgentRun[ProjectorT]],
    AsyncIterator[NativeEvent],
]
"""Produce native pydantic-ai events for the in-flight run."""

type Observe[PreparedT: PreparedRun, ProjectorT: AgentEventProjector] = Callable[
    [PreparedT, AgentRun[ProjectorT], AsyncIterator[NativeEvent]],
    AsyncIterator[NativeEvent],
]
"""Update turn accumulator state and re-yield each native event."""

type Trailer[PreparedT: PreparedRun, ProjectorT: AgentEventProjector] = Callable[
    [PreparedT, AgentRun[ProjectorT]],
    AsyncIterator[str],
]
"""Emit encoded chunks after finalize, such as end markers."""

type Finalize[
    PreparedT: PreparedRun, ProjectorT: AgentEventProjector, ResultT
] = Callable[
    [PreparedT, AgentRun[ProjectorT]],
    Awaitable[ResultT],
]
"""Shared cleanup: persist, close spans, and return the product response."""

type OnError[PreparedT: PreparedRun, ProjectorT: AgentEventProjector] = Callable[
    [PreparedT, AgentRun[ProjectorT], Exception],
    None,
]
"""Record product-specific failure telemetry; query may no-op."""

type OnSuccess[PreparedT: PreparedRun, ProjectorT: AgentEventProjector] = Callable[
    [PreparedT, AgentRun[ProjectorT]],
    None,
]
"""Record product-specific success telemetry; query may no-op."""


async def run_agent(  # pylint: disable=too-many-arguments
    prepared: PreparedT,
    *,
    start: StartRun[PreparedT, ProjectorT],
    native_events: NativeEvents[PreparedT, ProjectorT],
    observe: Observe[PreparedT, ProjectorT],
    finalize: Finalize[PreparedT, ProjectorT, ResultT],
    on_error: OnError[PreparedT, ProjectorT],
    on_success: OnSuccess[PreparedT, ProjectorT],
) -> ResultT:
    """Run a non-streaming agent request to a product response body.

    Args:
        prepared: Resolved request state.
        start: Build the agent run and projector.
        native_events: Native pydantic-ai event stream.
        observe: Record turn facts and re-yield events.
        finalize: Persist the turn after the outcome hook and inference close.
        on_error: Failure telemetry for swallowed native errors and leaks.
        on_success: Success telemetry when the projector drained without error.

    Returns:
        Value returned by finalize.

    """
    accumulator = TurnAccumulator.from_prepared(prepared)
    run = await start(prepared, accumulator)
    try:
        observed = observe(prepared, run, native_events(prepared, run))
        await run.projector.consume(observed)
        add_span_event(prepared.root_span, SpanEvents.LLM_RESPONSE_COMPLETED)
        if error := run.accumulator.error:
            on_error(prepared, run, error)
        else:
            on_success(prepared, run)
        end_inference_span(run)
        return await finalize(prepared, run)
    except Exception as exc:
        run.accumulator.error = exc
        on_error(prepared, run, exc)
        raise
    finally:
        end_inference_span(run)


async def stream_agent_run(  # pylint: disable=too-many-arguments
    prepared: PreparedT,
    *,
    start: StartRun[PreparedT, ProjectorT],
    native_events: NativeEvents[PreparedT, ProjectorT],
    observe: Observe[PreparedT, ProjectorT],
    finalize: Finalize[PreparedT, ProjectorT, ResultT],
    trailer: Trailer[PreparedT, ProjectorT],
    on_error: OnError[PreparedT, ProjectorT],
    on_success: OnSuccess[PreparedT, ProjectorT],
    media_type: str,
) -> StreamingResponse:
    """Run a streaming agent request and encode projected events as the body.

    Args:
        prepared: Resolved request state.
        start: Build the agent run and projector.
        native_events: Native pydantic-ai event stream.
        observe: Record turn facts and re-yield events.
        finalize: Persist after the projected stream ends.
        trailer: Extra encoded chunks after finalize.
        on_error: Failure telemetry for swallowed native errors and leaks.
        on_success: Success telemetry when the projector drained without error.
        media_type: Response Content-Type.

    Returns:
        Streaming HTTP response.

    """
    accumulator = TurnAccumulator.from_prepared(prepared)
    run = await start(prepared, accumulator)
    return StreamingResponse(
        _iter_stream_chunks(
            prepared,
            run,
            native_events=native_events,
            observe=observe,
            finalize=finalize,
            trailer=trailer,
            on_error=on_error,
            on_success=on_success,
        ),
        media_type=media_type,
    )


async def _iter_stream_chunks(  # pylint: disable=too-many-arguments
    prepared: PreparedT,
    run: AgentRun[ProjectorT],
    *,
    native_events: NativeEvents[PreparedT, ProjectorT],
    observe: Observe[PreparedT, ProjectorT],
    finalize: Finalize[PreparedT, ProjectorT, ResultT],
    trailer: Trailer[PreparedT, ProjectorT],
    on_error: OnError[PreparedT, ProjectorT],
    on_success: OnSuccess[PreparedT, ProjectorT],
) -> AsyncIterator[str]:
    """Encode projected events, then run the outcome hook, finalize, and trailer.

    Args:
        prepared: Resolved request state.
        run: In-flight agent run.
        native_events: Native pydantic-ai event stream.
        observe: Record turn facts and re-yield events.
        finalize: Persist after the projected stream ends.
        trailer: Extra encoded chunks after finalize.
        on_error: Failure telemetry for swallowed native errors and leaks.
        on_success: Success telemetry when the projector drained without error.

    Yields:
        Encoded stream body chunks.

    """
    try:
        observed = observe(prepared, run, native_events(prepared, run))
        async for event in run.projector.transform_stream(observed):
            yield run.projector.encode_event(event)
        add_span_event(prepared.root_span, SpanEvents.LLM_RESPONSE_COMPLETED)
        if error := run.accumulator.error:
            on_error(prepared, run, error)
        else:
            on_success(prepared, run)
        end_inference_span(run)
        await finalize(prepared, run)
        async for chunk in trailer(prepared, run):
            yield chunk
    except Exception as exc:
        run.accumulator.error = exc
        on_error(prepared, run, exc)
        raise
    finally:
        end_inference_span(run)
        prepared.root_span.end()
