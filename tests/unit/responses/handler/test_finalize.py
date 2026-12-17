"""Tests for Responses handler post-run persistence and span cleanup."""

import pytest
from pytest_mock import MockerFixture

from models.common.turn_summary import TurnSummary
from responses.handler.finalize import finalize_run
from tests.unit.responses.handler.helpers import make_prepared, make_projected_run
from utils.otel_tracing import SpanEvents


def _patch_finalize(
    mocker: MockerFixture, *, persist: bool, topic: str | None
) -> tuple:
    """Stub persist, title generation, and root-span helpers."""
    mocker.patch("responses.handler.finalize.set_span_attributes")
    mocker.patch(
        "responses.handler.finalize.root_span_turn_attributes", return_value={}
    )
    span_event = mocker.patch("responses.handler.finalize.add_span_event")
    topic_mock = mocker.patch(
        "responses.handler.finalize.maybe_topic_summary",
        new=mocker.AsyncMock(return_value=topic),
    )
    persist_mock = mocker.patch(
        "responses.handler.finalize.persist_stored_turn", return_value=persist
    )
    return persist_mock, topic_mock, span_event


@pytest.mark.asyncio
async def test_finalize_persists_generated_title(mocker: MockerFixture) -> None:
    """Finalize titles the conversation, persists it, and returns the envelope."""
    prepared = make_prepared()
    run = make_projected_run(mocker, prepared, output_text="hello world")
    summary = TurnSummary(id=prepared.resolved.run_id, llm_response="hello world")
    run.accumulator.turn_summary = summary
    persist, topic, span_event = _patch_finalize(mocker, persist=True, topic="title")

    result = await finalize_run(prepared, run)

    assert result is run.projector.final_response
    topic.assert_awaited_once_with(prepared, prepared.input_text)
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
    run = make_projected_run(mocker, prepared)
    persist, topic, span_event = _patch_finalize(mocker, persist=False, topic="title")

    await finalize_run(prepared, run)

    topic.assert_awaited_once()
    persist.assert_called_once()
    span_event.assert_not_called()


@pytest.mark.asyncio
async def test_finalize_persists_after_run_error(mocker: MockerFixture) -> None:
    """Swallowed failures still title and persist."""
    prepared = make_prepared()
    run = make_projected_run(mocker, prepared, status="failed", output_text="")
    run.accumulator.error = RuntimeError("model boom")
    persist, topic, _span_event = _patch_finalize(mocker, persist=True, topic=None)

    await finalize_run(prepared, run)

    topic.assert_awaited_once_with(prepared, prepared.input_text)
    persist.assert_called_once()
    assert persist.call_args.kwargs["topic_summary"] is None
