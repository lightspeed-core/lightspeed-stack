"""Persist stored turns and agentic display history after agent runs."""

from __future__ import annotations

from typing import Optional

from conversations.display_history.agentic.projection import AgentRunOutcome
from conversations.display_history.persistence.facade import store_agentic_turn
from models.common.agents import AgentRunDeps
from models.common.query import Attachment
from models.common.turn_summary import TurnSummary
from utils.query import store_query_results


def persist_stored_turn(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    *,
    store: bool,
    user_id: str,
    skip_userid_check: bool,
    conversation_id: Optional[str],
    model_id: str,
    started_at: str,
    completed_at: str,
    turn_summary: TurnSummary,
    query_text: str,
    agent_run_deps: AgentRunDeps,
    topic_summary: Optional[str] = None,
    attachments: Optional[list[Attachment]] = None,
    agent_run_outcome: Optional[AgentRunOutcome] = None,
) -> bool:
    """Persist transcript, conversation envelope, cache, and optional agentic history.

    Args:
        store: Whether the client asked to persist this turn.
        user_id: Authenticated user identifier.
        skip_userid_check: Whether user-id validation is skipped for cache/DB.
        conversation_id: Conversation to update, or None when not storing.
        model_id: Model identifier in provider/model form.
        started_at: Request start time as ISO 8601 UTC.
        completed_at: Request end time in the same format.
        turn_summary: Aggregated turn metadata and LLM response text.
        query_text: User query text for transcript and cache.
        agent_run_deps: Per-run collector from the agent run (may be empty).
        topic_summary: Optional title for a new conversation.
        attachments: Optional query attachments (transcript only; query path).
        agent_run_outcome: Completed or cancelled agent run, when available.

    Returns:
        True when the turn was stored, False when persistence was skipped.

    Raises:
        HTTPException: On database, cache, or IO errors from storage helpers.

    """
    if not store or conversation_id is None:
        return False

    turn_number = store_query_results(
        user_id=user_id,
        conversation_id=conversation_id,
        model=model_id,
        started_at=started_at,
        completed_at=completed_at,
        summary=turn_summary,
        query=query_text,
        skip_userid_check=skip_userid_check,
        attachments=attachments,
        topic_summary=topic_summary,
    )
    if agent_run_outcome is not None:
        store_agentic_turn(
            conversation_id,
            turn_number,
            agent_run_outcome,
            agent_run_deps,
        )
    return True
