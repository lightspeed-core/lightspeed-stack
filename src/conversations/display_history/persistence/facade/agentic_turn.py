"""Store an agentic display turn next to the conversation/turn envelope."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from pydantic_ai.messages import ModelMessage

from conversations.display_history.agentic.projection import (
    AgentRunOutcome,
    project_agent_turn_summary,
)
from conversations.display_history.persistence.models import UserAgenticTurn
from conversations.display_history.persistence.repository.agentic_turn import (
    insert_agentic_turn,
)
from log import get_logger
from models.common.agents import AgentRunDeps

logger = get_logger(__name__)


def store_agentic_turn(
    conversation_id: str,
    turn_number: int,
    run: AgentRunOutcome,
    deps: AgentRunDeps,
    *,
    input_messages: Sequence[ModelMessage] = (),
) -> Optional[UserAgenticTurn]:
    """Project an agent run and save agentic display history for one turn.

    The conversation row and turn envelope must already exist. Only the
    agentic turn row is written (status, items, token usage).

    Args:
        conversation_id: Conversation that owns the turn.
        turn_number: Turn index to attach agentic data to.
        run: Completed or cancelled agent run.
        deps: Per-run collector updated by capabilities.
        input_messages: Messages that belong to this turn but were passed to
            the run as message history (for example the user's message in an
            AG-UI run); see ``project_agent_turn_summary``.

    Returns:
        Saved agentic turn row, or None when the run has no run id.

    """
    summary = project_agent_turn_summary(run, deps, input_messages=input_messages)
    if summary is None:
        logger.debug("Skipping agentic persist: run was cancelled before it started")
        return None
    logger.debug(
        "Storing agentic turn conversation_id=%s turn_number=%s status=%s",
        conversation_id,
        turn_number,
        summary.status,
    )
    return insert_agentic_turn(conversation_id, turn_number, summary)
