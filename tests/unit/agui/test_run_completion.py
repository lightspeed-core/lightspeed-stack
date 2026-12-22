"""Unit tests for AG-UI run completes integration functions"""

import sqlite3
from datetime import datetime

import psycopg2
import pytest
from pydantic_ai import RunUsage
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart
from pytest_mock import MockerFixture, MockType
from sqlalchemy.exc import OperationalError

from agui.run_completion import record_run_persistence, record_run_token_usage
from conversations.agent_history.models import ResolvedAgentRun
from conversations.display_history.errors import ConversationHistoryDatabaseError
from models.common.agents import AgentRunDeps

STARTED_AT = "2026-12-09T10:00:00+00:00"
TURN_NUMBER = 3
RESOLVED_RUN = ResolvedAgentRun(
    run_id="run-1",
    conversation_id="conv_123e4567-e89b-12d3-a456-426614174000",
    message_history=[],
)
PROVIDER_ID = "openai"
MODEL_ID = "gpt-5.2"
INPUT_MESSAGES: list[ModelMessage] = [
    ModelRequest(parts=[UserPromptPart(content="What is my name?")])
]


USAGE = RunUsage(input_tokens=10, output_tokens=5, requests=2)


def _run_result(mocker: MockerFixture) -> MockType:
    """Return a completed-run stand-in with fixed usage."""
    run_result = mocker.Mock()
    run_result.usage = USAGE
    return run_result


def _patch(mocker: MockerFixture) -> tuple[MockType, MockType, MockType]:
    """Patch configuration, consume_tokens and the logger in ``agui.run_completion``."""
    config = mocker.patch("agui.run_completion.configuration")
    consume = mocker.patch("agui.run_completion.consume_tokens")
    logger = mocker.patch("agui.run_completion.logger")
    return config, consume, logger


def test_records_usage_with_resolved_model(mocker: MockerFixture) -> None:
    """Usage is charged to the user with the provider and model ids."""
    config, consume, logger = _patch(mocker)

    record_run_token_usage(USAGE, "user-1", PROVIDER_ID, MODEL_ID)

    consume.assert_called_once_with(
        quota_limiters=config.quota_limiters,
        token_usage_history=config.token_usage_history,
        user_id="user-1",
        input_tokens=10,
        output_tokens=5,
        model_id=MODEL_ID,
        provider_id=PROVIDER_ID,
    )
    logger.exception.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [psycopg2.Error("pg down"), sqlite3.Error("locked"), ValueError("bad value")],
)
def test_quota_database_error_is_logged_not_raised(
    mocker: MockerFixture, error: Exception
) -> None:
    """A failing quota update is logged and does not propagate."""
    _, consume, logger = _patch(mocker)
    consume.side_effect = error

    record_run_token_usage(USAGE, "user-1", PROVIDER_ID, MODEL_ID)

    consume.assert_called_once()
    logger.exception.assert_called_once()


def _patch_persistence(
    mocker: MockerFixture,
) -> tuple[MockType, MockType, MockType]:
    """Patch the display-history writers and the logger in ``agui.run_completion``.

    The turn writer returns ``TURN_NUMBER`` like the real one returns the new
    turn's number.
    """
    persist = mocker.patch(
        "agui.run_completion.persist_user_conversation_details",
        return_value=TURN_NUMBER,
    )
    store_agentic = mocker.patch("agui.run_completion.store_agentic_turn")
    logger = mocker.patch("agui.run_completion.logger")
    return persist, store_agentic, logger


def test_persistence_saves_conversation_and_turn(mocker: MockerFixture) -> None:
    """The turn is saved under the resolved ids with the run's model ids."""
    persist, _, logger = _patch_persistence(mocker)
    run_result = _run_result(mocker)

    record_run_persistence(
        run_result,
        user_id="user-1",
        resolved_run=RESOLVED_RUN,
        started_at=STARTED_AT,
        deps=AgentRunDeps(),
        provider_id=PROVIDER_ID,
        model_id=MODEL_ID,
        input_messages=INPUT_MESSAGES,
    )

    persist.assert_called_once()
    kwargs = persist.call_args.kwargs
    assert kwargs["user_id"] == "user-1"
    assert kwargs["conversation_id"] == RESOLVED_RUN.conversation_id
    assert kwargs["response_id"] == RESOLVED_RUN.run_id
    assert kwargs["model_id"] == MODEL_ID
    assert kwargs["provider_id"] == PROVIDER_ID
    assert kwargs["started_at"] == STARTED_AT
    assert kwargs["topic_summary"] is None
    assert datetime.fromisoformat(kwargs["completed_at"]) >= datetime.fromisoformat(
        STARTED_AT
    )
    logger.warning.assert_not_called()
    logger.exception.assert_not_called()


def test_persistence_skips_run_without_conversation(mocker: MockerFixture) -> None:
    """A run with no conversation id has nothing to persist."""
    persist, store_agentic, logger = _patch_persistence(mocker)
    run_result = _run_result(mocker)

    record_run_persistence(
        run_result,
        user_id="user-1",
        resolved_run=ResolvedAgentRun.stateless(),
        started_at=STARTED_AT,
        deps=AgentRunDeps(),
        provider_id=PROVIDER_ID,
        model_id=MODEL_ID,
        input_messages=INPUT_MESSAGES,
    )

    persist.assert_not_called()
    store_agentic.assert_not_called()
    logger.warning.assert_called_once()


def test_persistence_database_error_is_logged_not_raised(
    mocker: MockerFixture,
) -> None:
    """A failing turn write is logged, does not propagate, and skips the agentic turn."""
    persist, store_agentic, logger = _patch_persistence(mocker)
    persist.side_effect = OperationalError("INSERT", {}, Exception("locked"))
    run_result = _run_result(mocker)

    record_run_persistence(
        run_result,
        user_id="user-1",
        resolved_run=RESOLVED_RUN,
        started_at=STARTED_AT,
        deps=AgentRunDeps(),
        provider_id=PROVIDER_ID,
        model_id=MODEL_ID,
        input_messages=INPUT_MESSAGES,
    )

    persist.assert_called_once()
    store_agentic.assert_not_called()
    logger.exception.assert_called_once()


def test_persistence_stores_agentic_turn_for_saved_turn(
    mocker: MockerFixture,
) -> None:
    """The agentic turn is attached to the saved turn with the run and its deps."""
    _, store_agentic, logger = _patch_persistence(mocker)
    run_result = _run_result(mocker)
    deps = AgentRunDeps(context_status="compacted")

    record_run_persistence(
        run_result,
        user_id="user-1",
        resolved_run=RESOLVED_RUN,
        started_at=STARTED_AT,
        deps=deps,
        provider_id=PROVIDER_ID,
        model_id=MODEL_ID,
        input_messages=INPUT_MESSAGES,
    )

    store_agentic.assert_called_once_with(
        RESOLVED_RUN.conversation_id,
        TURN_NUMBER,
        run_result,
        deps,
        input_messages=INPUT_MESSAGES,
    )
    logger.exception.assert_not_called()


def test_persistence_stores_cancelled_run_as_agentic_turn(
    mocker: MockerFixture,
) -> None:
    """A cancelled run is persisted like a completed one, passed through as is."""
    persist, store_agentic, logger = _patch_persistence(mocker)
    cancelled = RunCancelled("The agent run was cancelled.", usage=USAGE)
    deps = AgentRunDeps()

    record_run_persistence(
        cancelled,
        user_id="user-1",
        resolved_run=RESOLVED_RUN,
        started_at=STARTED_AT,
        deps=deps,
        provider_id=PROVIDER_ID,
        model_id=MODEL_ID,
        input_messages=INPUT_MESSAGES,
    )

    persist.assert_called_once()
    store_agentic.assert_called_once_with(
        RESOLVED_RUN.conversation_id,
        TURN_NUMBER,
        cancelled,
        deps,
        input_messages=INPUT_MESSAGES,
    )
    logger.exception.assert_not_called()


def test_agentic_turn_database_error_is_logged_not_raised(
    mocker: MockerFixture,
) -> None:
    """A failing agentic turn write is logged and does not propagate."""
    persist, store_agentic, logger = _patch_persistence(mocker)
    store_agentic.side_effect = ConversationHistoryDatabaseError("insert agentic turn")
    run_result = _run_result(mocker)

    record_run_persistence(
        run_result,
        user_id="user-1",
        resolved_run=RESOLVED_RUN,
        started_at=STARTED_AT,
        deps=AgentRunDeps(),
        provider_id=PROVIDER_ID,
        model_id=MODEL_ID,
        input_messages=INPUT_MESSAGES,
    )

    persist.assert_called_once()
    store_agentic.assert_called_once()
    logger.exception.assert_called_once()
