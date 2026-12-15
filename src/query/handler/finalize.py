"""Post-run persistence and span cleanup for a query request."""

from datetime import UTC, datetime

from agent.execution.accumulator import TurnAccumulator
from agent.execution.persist import persist_stored_turn
from agent.execution.topic_summary import maybe_topic_summary
from models.api.responses.successful import QueryResponse
from models.common.turn_summary import TurnSummary
from query.handler.types import PreparedQueryRun, QueryAgentRun
from utils.otel_tracing import (
    SpanEvents,
    add_span_event,
    root_span_turn_attributes,
    set_span_attributes,
)


def finalize_root_span(
    prepared: PreparedQueryRun,
    turn_summary: TurnSummary,
    accumulator: TurnAccumulator,
    conversation_id: str,
) -> None:
    """Attach turn completion metadata to the request root span."""
    compacted = accumulator.deps.context_status == "compacted"
    set_span_attributes(
        prepared.root_span,
        root_span_turn_attributes(turn_summary, conversation_id, compacted),
    )


async def finalize_run(prepared: PreparedQueryRun, run: QueryAgentRun) -> QueryResponse:
    """Persist the turn, optional conversation title, and root-span metadata.

    Args:
        prepared: Resolved state for the run.
        run: In-flight agent run after observe and projection.

    Returns:
        Client-facing query response.

    """
    turn_summary = run.accumulator.turn_summary
    topic_summary = await maybe_topic_summary(prepared, prepared.original_request.query)
    completed_at = datetime.now(UTC)
    user_id, _, skip_userid_check, _ = prepared.auth
    conversation_id = prepared.client_conversation_id
    if persist_stored_turn(
        store=True,
        user_id=user_id,
        skip_userid_check=skip_userid_check,
        conversation_id=conversation_id or None,
        model_id=prepared.settings.model_id,
        started_at=prepared.started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        completed_at=completed_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        turn_summary=turn_summary,
        query_text=prepared.original_request.query,
        agent_run_deps=run.accumulator.deps,
        topic_summary=topic_summary,
        attachments=prepared.original_request.attachments,
        agent_run_outcome=run.accumulator.outcome,
    ):
        add_span_event(prepared.root_span, SpanEvents.TURN_PERSISTED)
    finalize_root_span(prepared, turn_summary, run.accumulator, conversation_id)
    return QueryResponse(
        conversation_id=conversation_id or None,
        response=turn_summary.llm_response,
        tool_calls=turn_summary.tool_calls,
        tool_results=turn_summary.tool_results,
        rag_chunks=turn_summary.rag_chunks,
        referenced_documents=turn_summary.referenced_documents,
        truncated=False,
        context_status=run.accumulator.deps.context_status,
        input_tokens=turn_summary.token_usage.input_tokens,
        output_tokens=turn_summary.token_usage.output_tokens,
        available_quotas=prepared.available_quotas,
    )
