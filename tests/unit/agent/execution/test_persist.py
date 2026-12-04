"""Tests for agent run persistence helpers."""

from datetime import UTC, datetime

import pytest
from pytest_mock import MockerFixture

from agent.execution.accumulator import TurnAccumulator
from agent.execution.persist import persist_stored_turn
from models.common.turn_summary import TurnSummary
from responses.handler.types import PreparedResponsesRun
from tests.unit.responses.handler.helpers import (
    TEST_CONVERSATION_UUID,
    make_prepared,
)


class TestPersistStoredTurn:
    """persist_stored_turn writes transcript, envelope, cache, and agentic rows."""

    @pytest.mark.parametrize(
        "prepared",
        [
            make_prepared(store=False),
            make_prepared(conversation_id=None),
        ],
        ids=["store_false", "no_conversation"],
    )
    def test_skips_when_not_persisted(
        self, mocker: MockerFixture, prepared: PreparedResponsesRun
    ) -> None:
        """Stateless requests and missing conversation ids are not persisted."""
        store = mocker.patch("agent.execution.persist.store_query_results")
        agentic = mocker.patch("agent.execution.persist.store_agentic_turn")
        accumulator = TurnAccumulator.from_prepared(prepared)
        result = persist_stored_turn(
            store=prepared.original_request.store,
            user_id=prepared.auth[0],
            skip_userid_check=prepared.auth[2],
            conversation_id=prepared.original_request.conversation,
            model_id=prepared.settings.model_id,
            started_at=prepared.started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            completed_at=datetime(2024, 1, 1, tzinfo=UTC).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            turn_summary=TurnSummary(),
            query_text=prepared.input_text,
            agent_run_deps=accumulator.deps,
        )
        assert result is False
        store.assert_not_called()
        agentic.assert_not_called()

    def test_writes_envelope_and_agentic_when_outcome_present(
        self, mocker: MockerFixture
    ) -> None:
        """Stored conversations write envelope and agentic display history."""
        store = mocker.patch(
            "agent.execution.persist.store_query_results", return_value=1
        )
        agentic = mocker.patch("agent.execution.persist.store_agentic_turn")
        prepared = make_prepared()
        accumulator = TurnAccumulator.from_prepared(prepared)
        outcome = mocker.MagicMock()
        accumulator.outcome = outcome
        result = persist_stored_turn(
            store=True,
            user_id=prepared.auth[0],
            skip_userid_check=prepared.auth[2],
            conversation_id=prepared.original_request.conversation,
            model_id=prepared.settings.model_id,
            started_at=prepared.started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            completed_at=datetime(2024, 1, 2, tzinfo=UTC).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            turn_summary=TurnSummary(),
            query_text=prepared.input_text,
            agent_run_deps=accumulator.deps,
            topic_summary="title",
            agent_run_outcome=outcome,
        )
        assert result is True
        store.assert_called_once()
        assert store.call_args.kwargs["conversation_id"] == TEST_CONVERSATION_UUID
        assert store.call_args.kwargs["topic_summary"] == "title"
        agentic.assert_called_once_with(
            TEST_CONVERSATION_UUID, 1, outcome, accumulator.deps
        )

    def test_skips_agentic_when_outcome_missing(self, mocker: MockerFixture) -> None:
        """Envelope is stored even when the agent run never produced an outcome."""
        mocker.patch("agent.execution.persist.store_query_results", return_value=1)
        agentic = mocker.patch("agent.execution.persist.store_agentic_turn")
        prepared = make_prepared()
        accumulator = TurnAccumulator.from_prepared(prepared)
        result = persist_stored_turn(
            store=True,
            user_id=prepared.auth[0],
            skip_userid_check=prepared.auth[2],
            conversation_id=prepared.original_request.conversation,
            model_id=prepared.settings.model_id,
            started_at=prepared.started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            completed_at=datetime(2024, 1, 2, tzinfo=UTC).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            turn_summary=TurnSummary(),
            query_text=prepared.input_text,
            agent_run_deps=accumulator.deps,
        )
        assert result is True
        agentic.assert_not_called()
