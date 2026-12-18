"""Tests for query handler post-run persistence and span cleanup."""

import pytest
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.run import AgentRunResult
from pytest_mock import MockerFixture

from models.common.turn_summary import TurnSummary
from query.handler.finalize import finalize_run
from tests.unit.agent.execution.helpers import make_run
from tests.unit.query.handler.helpers import make_prepared
from utils.otel_tracing import SpanEvents


def _patch_finalize(
    mocker: MockerFixture, *, persist: bool, topic: str | None
) -> tuple:
    """Stub persist, title generation, and root-span helpers."""
    mocker.patch("query.handler.finalize.set_span_attributes")
    mocker.patch("query.handler.finalize.root_span_turn_attributes", return_value={})
    span_event = mocker.patch("query.handler.finalize.add_span_event")
    topic_mock = mocker.patch(
        "query.handler.finalize.maybe_topic_summary",
        new=mocker.AsyncMock(return_value=topic),
    )
    persist_mock = mocker.patch(
        "query.handler.finalize.persist_stored_turn", return_value=persist
    )
    return persist_mock, topic_mock, span_event


def _successful_outcome(mocker: MockerFixture) -> AgentRunResult:
    """Build a minimal successful agent outcome for finalize tests."""
    outcome = mocker.MagicMock(spec=AgentRunResult)
    outcome.response = ModelResponse(
        parts=[TextPart(content="ok")], finish_reason="stop"
    )
    return outcome


@pytest.mark.asyncio
async def test_finalize_persists_generated_title(mocker: MockerFixture) -> None:
    """Finalize titles the conversation, persists it, and returns QueryResponse."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    run.projector.model_id = prepared.settings.model_id
    run.accumulator.outcome = _successful_outcome(mocker)
    summary = TurnSummary(id=prepared.resolved.run_id, llm_response="hello world")
    run.accumulator.turn_summary = summary
    persist, topic, span_event = _patch_finalize(mocker, persist=True, topic="title")

    result = await finalize_run(prepared, run)

    assert result.response == "hello world"
    assert result.conversation_id == prepared.client_conversation_id
    topic.assert_awaited_once_with(prepared, prepared.original_request.query)
    persist.assert_called_once()
    assert persist.call_args.kwargs["turn_summary"] is summary
    assert persist.call_args.kwargs["topic_summary"] == "title"
    span_event.assert_any_call(prepared.root_span, SpanEvents.TURN_PERSISTED)


@pytest.mark.asyncio
async def test_finalize_omits_persisted_event_when_store_skipped(
    mocker: MockerFixture,
) -> None:
    """A skipped store still generates a title but does not emit TURN_PERSISTED."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    run.projector.model_id = prepared.settings.model_id
    run.accumulator.outcome = _successful_outcome(mocker)
    persist, topic, span_event = _patch_finalize(mocker, persist=False, topic="title")

    await finalize_run(prepared, run)

    topic.assert_awaited_once()
    persist.assert_called_once()
    span_event.assert_not_called()
