"""Tests for agent run persistence helpers."""

from datetime import UTC, datetime

import pytest
from pytest_mock import MockerFixture

from agent.execution.accumulator import TurnAccumulator
from agent.execution.persist import persist_stored_turn
from agent.execution.prepared import PreparedRun
from models.common.turn_summary import TurnSummary
from tests.unit.agent.execution.helpers import make_prepared

_QUERY_TEXT = "user query"


def _persist_kwargs(
    prepared: PreparedRun,
    *,
    store: bool,
    conversation_id: str | None,
    accumulator: TurnAccumulator | None = None,
) -> dict:
    """Common keyword arguments for persist_stored_turn in these tests."""
    acc = accumulator or TurnAccumulator.from_prepared(prepared)
    return {
        "store": store,
        "user_id": prepared.auth[0],
        "skip_userid_check": prepared.auth[2],
        "conversation_id": conversation_id,
        "model_id": prepared.settings.model_id,
        "started_at": prepared.started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "completed_at": datetime(2024, 1, 2, tzinfo=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "turn_summary": TurnSummary(),
        "query_text": _QUERY_TEXT,
        "agent_run_deps": acc.deps,
    }


class TestPersistStoredTurn:
    """persist_stored_turn writes transcript, envelope, cache, and agentic rows."""

    @pytest.mark.parametrize(
        ("store", "conversation_id"),
        [(False, "conv_test"), (True, None)],
        ids=["store_false", "no_conversation"],
    )
    def test_skips_when_not_persisted(
        self,
        mocker: MockerFixture,
        store: bool,
        conversation_id: str | None,
    ) -> None:
        """Stateless requests and missing conversation ids are not persisted."""
        store_mock = mocker.patch("agent.execution.persist.store_query_results")
        agentic = mocker.patch("agent.execution.persist.store_agentic_turn")
        prepared = make_prepared()
        kwargs = _persist_kwargs(prepared, store=store, conversation_id=conversation_id)
        kwargs["completed_at"] = datetime(2024, 1, 1, tzinfo=UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        result = persist_stored_turn(**kwargs)
        assert result is False
        store_mock.assert_not_called()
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
            **_persist_kwargs(
                prepared,
                store=True,
                conversation_id=prepared.resolved.conversation_id,
                accumulator=accumulator,
            ),
            topic_summary="title",
            agent_run_outcome=outcome,
        )
        assert result is True
        store.assert_called_once()
        assert store.call_args.kwargs["conversation_id"] == "conv_test"
        assert store.call_args.kwargs["topic_summary"] == "title"
        agentic.assert_called_once_with("conv_test", 1, outcome, accumulator.deps)

    def test_skips_agentic_when_outcome_missing(self, mocker: MockerFixture) -> None:
        """Envelope is stored even when the agent run never produced an outcome."""
        mocker.patch("agent.execution.persist.store_query_results", return_value=1)
        agentic = mocker.patch("agent.execution.persist.store_agentic_turn")
        prepared = make_prepared()
        accumulator = TurnAccumulator.from_prepared(prepared)
        result = persist_stored_turn(
            **_persist_kwargs(
                prepared,
                store=True,
                conversation_id=prepared.resolved.conversation_id,
                accumulator=accumulator,
            )
        )
        assert result is True
        agentic.assert_not_called()
