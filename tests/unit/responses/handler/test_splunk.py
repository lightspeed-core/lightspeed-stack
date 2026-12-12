"""Unit tests for agent-loop Responses Splunk telemetry."""

from datetime import UTC, datetime

from pytest_mock import MockerFixture

from models.common.turn_summary import TurnSummary
from responses.handler.splunk import (
    queue_blocked_event,
    queue_completed_event,
    queue_error_event,
)
from tests.unit.responses.handler.helpers import TEST_CONVERSATION_UUID, make_prepared
from utils.token_counter import TokenCounter


def test_completed_includes_token_usage(mocker: MockerFixture) -> None:
    """Completed path queues responses_completed with token counts."""
    queue = mocker.patch("responses.handler.splunk._queue_event")
    prepared = make_prepared()
    summary = TurnSummary(token_usage=TokenCounter(input_tokens=1, output_tokens=2))
    completed_at = datetime(2024, 1, 1, 0, 0, 5, tzinfo=UTC)
    queue_completed_event(prepared, summary, completed_at, "answer")
    queue.assert_called_once()
    assert queue.call_args.args[0] is prepared
    assert queue.call_args.kwargs["sourcetype"] == "responses_completed"
    assert queue.call_args.kwargs["response_text"] == "answer"
    assert queue.call_args.kwargs["input_tokens"] == 1
    assert queue.call_args.kwargs["output_tokens"] == 2
    assert queue.call_args.kwargs["inference_time"] == 5.0


def test_blocked_uses_shield_sourcetype(mocker: MockerFixture) -> None:
    """Shield refusal queues responses_shield_blocked without token counts."""
    queue = mocker.patch("responses.handler.splunk._queue_event")
    prepared = make_prepared()
    queue_blocked_event(prepared, datetime(2024, 1, 1, 0, 0, 5, tzinfo=UTC), "sorry")
    queue.assert_called_once()
    assert queue.call_args.kwargs["sourcetype"] == "responses_shield_blocked"
    assert queue.call_args.kwargs["response_text"] == "sorry"
    assert "input_tokens" not in queue.call_args.kwargs


def test_error_is_fire_and_forget(mocker: MockerFixture) -> None:
    """Errors queue responses_error with the exception type name."""
    queue = mocker.patch("responses.handler.splunk._queue_event")
    prepared = make_prepared(conversation_id=None)
    queue_error_event(prepared, RuntimeError("x"))
    queue.assert_called_once()
    assert queue.call_args.kwargs["sourcetype"] == "responses_error"
    assert queue.call_args.kwargs["response_text"] == "RuntimeError"
    assert queue.call_args.kwargs["fire_and_forget"] is True


def test_queue_event_uses_prepared_conversation_id(mocker: MockerFixture) -> None:
    """The payload carries conversation id and model from prepared state."""
    dispatch = mocker.patch("responses.handler.splunk.dispatch_splunk_event")
    prepared = make_prepared()
    queue_completed_event(
        prepared,
        TurnSummary(),
        datetime(2024, 1, 1, 0, 0, 5, tzinfo=UTC),
        "answer",
    )
    dispatch.assert_called_once()
    event = dispatch.call_args.args[0]
    assert event["conversation_id"] == TEST_CONVERSATION_UUID
    assert event["model"] == prepared.settings.model_id
    assert event["input_text"] == prepared.input_text
    assert dispatch.call_args.args[1] == "responses_completed"
