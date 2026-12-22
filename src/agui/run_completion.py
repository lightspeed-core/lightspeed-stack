"""Work done after an AG-UI agent run ends (token accounting and persistence)."""

import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime

import psycopg2
from pydantic_ai import RunUsage
from pydantic_ai.messages import ModelMessage
from sqlalchemy.exc import SQLAlchemyError

from configuration import configuration
from conversations.agent_history.models import ResolvedAgentRun
from conversations.display_history.agentic.projection import AgentRunOutcome
from conversations.display_history.errors import ConversationHistoryDatabaseError
from conversations.display_history.persistence.facade import store_agentic_turn
from log import get_logger
from models.common.agents import AgentRunDeps
from utils.query import persist_user_conversation_details
from utils.quota_utils import consume_tokens
from utils.token_counter import TokenCounter

logger = get_logger(__name__)


def record_run_token_usage(
    usage: RunUsage, user_id: str, provider_id: str, model_id: str
) -> None:
    """Charge an agent run's token usage against the quota limiters.

    Takes the usage rather than the run so that completed and cancelled runs
    are charged the same way. Runs after the response has been streamed, so
    it never raises: when the quota database update fails, the problem is
    logged and accounting is skipped.

    Parameters:
        usage: Token usage of the completed or cancelled run.
        user_id: User the tokens are charged to.
        provider_id: Resolved provider id the run used.
        model_id: Resolved model id the run used.

    """
    token_counter = TokenCounter.from_run_usage(usage)

    try:
        consume_tokens(
            quota_limiters=configuration.quota_limiters,
            token_usage_history=configuration.token_usage_history,
            user_id=user_id,
            input_tokens=token_counter.input_tokens,
            output_tokens=token_counter.output_tokens,
            model_id=model_id,
            provider_id=provider_id,
        )
    except (psycopg2.Error, sqlite3.Error, ValueError):
        logger.exception("Error consuming tokens; skipping token accounting")


def _record_agentic_turn(
    run: AgentRunOutcome,
    *,
    conversation_id: str,
    turn_number: int,
    deps: AgentRunDeps,
    input_messages: Sequence[ModelMessage],
) -> None:
    """Save the agentic display turn for a persisted server-mode run.

    Writes the ``UserAgenticTurn`` row (status, input/output items, token
    usage, citations) that the v3 Conversations API needs to show the turn.
    The ``UserConversation`` and ``UserTurn`` rows must already exist. Runs
    after the response has been streamed, so it never raises: a database
    failure is logged and the agentic turn is skipped.

    Parameters:
        run: The completed or cancelled agent run. A cancelled run is
            stored with the ``interrupted`` status.
        conversation_id: Conversation that owns the turn (prefix optional).
        turn_number: Turn number returned when the ``UserTurn`` was saved.
        deps: Per-run collector the agent's capabilities filled during the run.
        input_messages: Client messages sent with the run, after the AG-UI
            adapter's sanitizing, shown as the turn's input.

    """
    try:
        store_agentic_turn(
            conversation_id,
            turn_number,
            run,
            deps,
            input_messages=input_messages,
        )
    except ConversationHistoryDatabaseError:
        logger.exception("Error persisting agentic turn; skipping agentic history")


def record_run_persistence(  # pylint: disable=too-many-arguments
    run: AgentRunOutcome,
    *,
    user_id: str,
    resolved_run: ResolvedAgentRun,
    started_at: str,
    deps: AgentRunDeps,
    provider_id: str,
    model_id: str,
    input_messages: Sequence[ModelMessage],
) -> None:
    """Save the display-history conversation and turns for a server-mode run.

    StepPersistence stores the agent steps during the run; this writes the
    matching ``UserConversation`` and ``UserTurn`` rows so the thread can be
    found, access-checked, and continued on the next request, followed by the
    ``UserAgenticTurn`` row that the v3 Conversations API displays. Runs after
    the response has been streamed, so it never raises: problems are logged
    and persistence is skipped.

    Parameters:
        run: The completed or cancelled agent run, used for the agentic
            display turn.
        user_id: User who owns the conversation.
        resolved_run: Ids used for this run; ``run_id`` is stored as the
            turn's response id.
        started_at: ISO 8601 timestamp taken before the run started.
        deps: Per-run collector passed to the agent run, used for the
            agentic display turn.
        provider_id: Resolved provider id the run used, stored on the
            conversation and turn rows.
        model_id: Resolved model id the run used, stored on the
            conversation and turn rows.
        input_messages: Client messages sent with the run, after the AG-UI
            adapter's sanitizing, so they match what the agent received. The
            adapter passes them to the agent as message history rather than
            as a prompt, so ``run.new_messages()`` leaves them out;
            they are stored as the turn's input.

    """
    if resolved_run.conversation_id is None:
        logger.warning("Run has no conversation id; skipping persistence")
        return

    try:
        turn_number = persist_user_conversation_details(
            user_id=user_id,
            conversation_id=resolved_run.conversation_id,
            started_at=started_at,
            completed_at=datetime.now(UTC).isoformat(),
            model_id=model_id,
            provider_id=provider_id,
            topic_summary=None,
            response_id=resolved_run.run_id,
        )
    except SQLAlchemyError:
        logger.exception("Error persisting conversation details; skipping persistence")
        return

    _record_agentic_turn(
        run,
        conversation_id=resolved_run.conversation_id,
        turn_number=turn_number,
        deps=deps,
        input_messages=input_messages,
    )
