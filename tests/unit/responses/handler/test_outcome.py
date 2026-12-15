"""Tests for Responses handler outcome telemetry hooks."""

from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import ModelResponse, TextPart
from pytest_mock import MockerFixture

from metrics import recording
from models.common.turn_summary import TurnSummary
from responses.handler.outcome import on_run_error, on_run_success
from tests.unit.responses.handler.helpers import make_prepared, make_projected_run
from utils.blocked_turns import SHIELD_BLOCKED_METADATA_KEY


def test_on_run_success_records_completed_telemetry(mocker: MockerFixture) -> None:
    """A completed run records duration, usage attrs, and completed Splunk."""
    prepared = make_prepared()
    run = make_projected_run(mocker, prepared, output_text="hello world")
    summary = TurnSummary(id=prepared.resolved.run_id, llm_response="hello world")
    run.accumulator.turn_summary = summary
    duration_metric = mocker.patch(
        "responses.handler.outcome.recording.record_llm_inference_duration"
    )
    set_attrs = mocker.patch("responses.handler.outcome.set_span_attributes")
    queue_completed = mocker.patch("responses.handler.outcome.queue_completed_event")
    queue_blocked = mocker.patch("responses.handler.outcome.queue_blocked_event")

    on_run_success(prepared, run)

    assert duration_metric.call_args.args[3] == recording.LLM_INFERENCE_RESULT_SUCCESS
    assert set_attrs.call_args.args[0] is run.inference_span
    queue_blocked.assert_not_called()
    queue_completed.assert_called_once()
    assert queue_completed.call_args.args[1] is summary
    assert queue_completed.call_args.args[3] == "hello world"


def test_on_run_success_queues_blocked_event_for_shield_refusal(
    mocker: MockerFixture,
) -> None:
    """A shield-rejected run emits shield-blocked telemetry instead of completed."""
    prepared = make_prepared()
    run = make_projected_run(mocker, prepared, output_text="I cannot help with that")
    run.accumulator.outcome = RunCancelled(
        "stopped",
        messages=[
            ModelResponse(
                [TextPart("I cannot help with that")],
                metadata={SHIELD_BLOCKED_METADATA_KEY: True},
            )
        ],
        run_id="run-1",
    )
    mocker.patch("responses.handler.outcome.recording.record_llm_inference_duration")
    mocker.patch("responses.handler.outcome.set_span_attributes")
    queue_completed = mocker.patch("responses.handler.outcome.queue_completed_event")
    queue_blocked = mocker.patch("responses.handler.outcome.queue_blocked_event")

    on_run_success(prepared, run)

    queue_completed.assert_not_called()
    queue_blocked.assert_called_once()
    assert queue_blocked.call_args.args[2] == "I cannot help with that"


def test_on_run_error_records_splunk_and_metrics(mocker: MockerFixture) -> None:
    """Failure Splunk, span exception, and failure metrics are recorded together."""
    queue = mocker.patch("responses.handler.outcome.queue_error_event")
    record_exc = mocker.patch("responses.handler.outcome.record_exception")
    fail = mocker.patch("responses.handler.outcome.recording.record_llm_failure")
    duration_metric = mocker.patch(
        "responses.handler.outcome.recording.record_llm_inference_duration"
    )
    prepared = make_prepared()
    run = make_projected_run(mocker, prepared)
    error = RuntimeError("boom")

    on_run_error(prepared, run, error)

    queue.assert_called_once_with(prepared, error)
    record_exc.assert_called_once_with(run.inference_span, error)
    fail.assert_called_once()
    assert duration_metric.call_args.args[3] == recording.LLM_INFERENCE_RESULT_FAILURE


def test_on_run_error_records_metrics_when_inference_span_unsampled(
    mocker: MockerFixture,
) -> None:
    """Failure metrics are recorded when tracing is disabled or the span is not sampled."""
    queue = mocker.patch("responses.handler.outcome.queue_error_event")
    record_exc = mocker.patch("responses.handler.outcome.record_exception")
    fail = mocker.patch("responses.handler.outcome.recording.record_llm_failure")
    duration_metric = mocker.patch(
        "responses.handler.outcome.recording.record_llm_inference_duration"
    )
    prepared = make_prepared()
    run = make_projected_run(mocker, prepared)
    mocker.patch.object(run.inference_span, "is_recording", return_value=False)
    error = RuntimeError("boom")

    on_run_error(prepared, run, error)

    queue.assert_called_once_with(prepared, error)
    record_exc.assert_not_called()
    fail.assert_called_once()
    assert duration_metric.call_args.args[3] == recording.LLM_INFERENCE_RESULT_FAILURE
