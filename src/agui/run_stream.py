"""Start AG-UI agent runs and record their results when they complete or are cancelled."""

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any, Optional

from ag_ui.core import BaseEvent
from opentelemetry import trace
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.ui.ag_ui import AGUIAdapter

from agui.run_completion import record_run_persistence, record_run_token_usage
from agui.run_tracing import AGUIRunSpans
from agui.utils import aclose_if_supported
from conversations.agent_history.models import ResolvedAgentRun
from conversations.display_history.agentic.projection import AgentRunOutcome
from log import get_logger
from models.common.agents import AgentRunDeps

logger = get_logger(__name__)


async def _record_external_cancellation(
    stream: AsyncIterator[BaseEvent],
    record_cancelled_run: Callable[[RunCancelled], None],
) -> AsyncIterator[BaseEvent]:
    """Re-yield the run's events and record the run if its task is cancelled.

    A client disconnect cancels the task streaming the response, which ends
    the run with ``asyncio.CancelledError`` rather than ``RunCancelled``: the
    adapter's ``on_complete`` and ``on_cancel`` callbacks never run for it.
    Pydantic AI attaches the run's state (usage and messages so far) to the
    propagating error, so it is recovered here and recorded before the
    cancellation continues. The error is always re-raised so the server can
    finish tearing down the request.

    A generator closed with ``GeneratorExit`` instead (the cancellation landed
    outside this generator, for example while the response was being sent)
    carries no run state and is not recorded. The wrapped stream is closed
    right away so the run is torn down, and StepPersistence still saves the
    run's steps.

    Parameters:
        stream: The adapter's AG-UI event stream.
        record_cancelled_run: Records a cancelled run. Must not raise.

    Yields:
        The adapter's events, unchanged.

    Raises:
        asyncio.CancelledError: Re-raised after the run has been recorded.

    """
    try:
        async for event in stream:
            yield event
    except asyncio.CancelledError as exc:
        cancelled = RunCancelled.from_cancellation(exc)
        if cancelled is None:
            logger.debug("AG-UI run cancelled before it started; nothing to record")
        else:
            # Anything raised here would replace the CancelledError and break
            # the server's cancellation handling, so failures are only logged.
            try:
                record_cancelled_run(cancelled)
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Error recording cancelled AG-UI run")
        raise
    finally:
        # Tear down the run now if this generator is closed early, rather
        # than when the stream is garbage-collected.
        await aclose_if_supported(stream)


def run_agui_stream(  # pylint: disable=too-many-arguments
    adapter: AGUIAdapter[AgentRunDeps, Any],
    *,
    user_id: str,
    provider_id: str,
    model_id: str,
    resolved_run: Optional[ResolvedAgentRun],
    root_span: trace.Span,
) -> AsyncIterator[BaseEvent]:
    """Start the agent run and record its results when it ends.

    Token usage is recorded when the run completes or is cancelled. In
    server mode the stored history is prepended to the client's messages,
    the resolved ids are passed to the run so StepPersistence records the
    same ids that are later persisted as the display turn, and the
    conversation and turns are saved; a cancelled run is saved as an
    interrupted turn.

    A run can be cancelled in two ways, and each ends it differently:

    * First-party cancellation (``RunContext.cancel()`` or a cancellation
      token) ends it with ``RunCancelled``, which the adapter handles and
      passes to ``on_cancel``.
    * External cancellation, such as a client disconnect, ends it with
      ``asyncio.CancelledError``, which the adapter does not handle; the
      wrapping generator records it instead.

    Only one of the two applies to a run, so a run is never recorded twice.

    Parameters:
        adapter: AG-UI adapter bound to the agent and run input.
        user_id: User the run is charged to and persisted for.
        provider_id: Resolved provider id, used for token accounting and
            stored on the persisted turn.
        model_id: Resolved model id, used for token accounting and stored on
            the persisted turn.
        resolved_run: Resolved server-mode run, or None in client mode.
        root_span: The request's ``agui.handle_request`` span. The returned
            stream owns it from here on: ``agui.execute`` and
            ``llm.inference`` are opened beneath it when the stream starts,
            and all three spans end when the stream finishes.

    Returns:
        The AG-UI event stream for the run.

    """
    started_at = datetime.now(UTC).isoformat()
    # Filled in by the agent's capabilities during the run; read afterwards
    # to build the agentic display turn.
    run_deps = AgentRunDeps()
    spans = AGUIRunSpans(root_span, provider_id=provider_id, model_id=model_id)

    def record_run(run: AgentRunOutcome) -> None:
        """Record token usage and, in server mode, persist the run.

        Runs after the response has streamed or been cut off, so it must not
        raise. For a cancelled run the usage is a lower bound: a model
        response cut off mid-stream usually reports no tokens yet.

        Parameters:
            run: The completed or cancelled agent run.

        """
        record_run_token_usage(run.usage, user_id, provider_id, model_id)
        if resolved_run is not None:
            record_run_persistence(
                run,
                user_id=user_id,
                resolved_run=resolved_run,
                started_at=started_at,
                deps=run_deps,
                provider_id=provider_id,
                model_id=model_id,
                input_messages=adapter.sanitize_messages(
                    adapter.messages,
                    deferred_tool_results=adapter.deferred_tool_results,
                ),
            )

        spans.record_run_result(run)

    if resolved_run is None:
        stream = adapter.run_stream(
            on_complete=record_run, on_cancel=record_run, deps=run_deps
        )
    else:
        stream = adapter.run_stream(
            on_complete=record_run,
            on_cancel=record_run,
            deps=run_deps,
            message_history=resolved_run.message_history,
            conversation_id=resolved_run.conversation_id,
            run_id=resolved_run.run_id,
        )
    return spans.trace_stream(_record_external_cancellation(stream, record_run))
