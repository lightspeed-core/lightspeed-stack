"""Post-run persistence and span cleanup for a Responses request."""

from datetime import UTC, datetime

from agent.execution.accumulator import TurnAccumulator
from agent.execution.persist import persist_stored_turn
from agent.execution.topic_summary import maybe_topic_summary
from models.common.turn_summary import TurnSummary
from responses.handler.types import PreparedResponsesRun, ResponsesAgentRun
from responses.models import ResponseObject
from utils.otel_tracing import (
    SpanEvents,
    add_span_event,
    root_span_turn_attributes,
    set_span_attributes,
)


def finalize_root_span(
    prepared: PreparedResponsesRun,
    turn_summary: TurnSummary,
    accumulator: TurnAccumulator,
) -> None:
    """Attach turn completion metadata to the request root span."""
    set_span_attributes(
        prepared.root_span,
        root_span_turn_attributes(
            turn_summary,
            prepared.original_request.conversation,
            compacted=accumulator.deps.context_status == "compacted",
        ),
    )


async def finalize_run(
    prepared: PreparedResponsesRun, run: ResponsesAgentRun
) -> ResponseObject:
    """Persist the turn, optional conversation title, and root-span metadata.

    Args:
        prepared: Resolved state for the run.
        run: In-flight agent run after observe and projection.

    Returns:
        Final OpenResponses response from the projector.

    """
    completed_at = datetime.now(UTC)
    user_id, _, skip_userid_check, _ = prepared.auth
    response = run.projector.final_response
    turn_summary = run.accumulator.turn_summary
    if not turn_summary.llm_response:
        turn_summary.llm_response = response.output_text
    topic_summary = await maybe_topic_summary(prepared, prepared.input_text)
    if persist_stored_turn(
        store=prepared.original_request.store,
        user_id=user_id,
        skip_userid_check=skip_userid_check,
        conversation_id=prepared.original_request.conversation,
        model_id=prepared.settings.model_id,
        started_at=prepared.started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        completed_at=completed_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        turn_summary=turn_summary,
        query_text=prepared.input_text,
        agent_run_deps=run.accumulator.deps,
        topic_summary=topic_summary,
        agent_run_outcome=run.accumulator.outcome,
    ):
        add_span_event(prepared.root_span, SpanEvents.TURN_PERSISTED)
    finalize_root_span(prepared, turn_summary, run.accumulator)
    return response
