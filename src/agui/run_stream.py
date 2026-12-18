"""Start AG-UI agent runs and record their results when they complete."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Optional

from ag_ui.core import BaseEvent
from opentelemetry import trace
from pydantic_ai import AgentRunResult
from pydantic_ai.ui.ag_ui import AGUIAdapter

from agui.run_completion import record_run_persistence, record_run_token_usage
from agui.run_tracing import AGUIRunSpans
from conversations.agent_history.models import ResolvedAgentRun
from models.common.agents import AgentRunDeps


def run_agui_stream(  # pylint: disable=too-many-arguments
    adapter: AGUIAdapter[AgentRunDeps, Any],
    *,
    user_id: str,
    provider_id: str,
    model_id: str,
    resolved_run: Optional[ResolvedAgentRun],
    root_span: trace.Span,
) -> AsyncIterator[BaseEvent]:
    """Start the agent run and record its results when it completes.

    Token usage is always recorded when the run completes. In server mode the
    stored history is prepended to the client's messages, the resolved ids are
    passed to the run so StepPersistence records the same ids that are later
    persisted as the display turn, and the conversation and turns are saved
    on completion.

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

    def record_run_result(run_result: AgentRunResult) -> None:
        """Record token usage and, in server mode, persist the run.

        Runs after the response has streamed, so it must not raise.

        Parameters:
            run_result: The completed agent run.

        """
        spans.record_run_result(run_result)
        record_run_token_usage(run_result, user_id, provider_id, model_id)
        if resolved_run is not None:
            record_run_persistence(
                run_result,
                user_id=user_id,
                resolved_run=resolved_run,
                started_at=started_at,
                deps=run_deps,
                provider_id=provider_id,
                model_id=model_id,
                input_messages=adapter.messages,
            )

    if resolved_run is None:
        return spans.trace_stream(
            adapter.run_stream(on_complete=record_run_result, deps=run_deps)
        )
    return spans.trace_stream(
        adapter.run_stream(
            on_complete=record_run_result,
            deps=run_deps,
            message_history=resolved_run.message_history,
            conversation_id=resolved_run.conversation_id,
            run_id=resolved_run.run_id,
        )
    )
