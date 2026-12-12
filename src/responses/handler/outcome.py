"""Success and failure telemetry hooks for a Responses agent run."""

import time
from datetime import UTC, datetime

from metrics import recording
from responses.handler.splunk import (
    queue_blocked_event,
    queue_completed_event,
    queue_error_event,
)
from responses.handler.types import PreparedResponsesRun, ResponsesAgentRun
from utils.blocked_turns import shield_refusal_of
from utils.otel_tracing import (
    llm_inference_span_attributes,
    record_exception,
    set_span_attributes,
)
from utils.query import extract_provider_and_model_from_model_id


def on_run_error(
    prepared: PreparedResponsesRun, run: ResponsesAgentRun, exc: Exception
) -> None:
    """Record failure Splunk, metrics, and span exception for the run."""
    queue_error_event(prepared, exc)
    provider, model = extract_provider_and_model_from_model_id(
        prepared.settings.model_id
    )
    recording.record_llm_failure(provider, model, prepared.endpoint_path)
    recording.record_llm_inference_duration(
        provider,
        model,
        prepared.endpoint_path,
        recording.LLM_INFERENCE_RESULT_FAILURE,
        time.monotonic() - run.inference_start_time,
    )
    if run.inference_span.is_recording():
        record_exception(run.inference_span, exc)


def on_run_success(prepared: PreparedResponsesRun, run: ResponsesAgentRun) -> None:
    """Record success metrics, inference usage, and Splunk for the run."""
    inference_time = time.monotonic() - run.inference_start_time
    provider, model = extract_provider_and_model_from_model_id(
        prepared.settings.model_id
    )
    recording.record_llm_inference_duration(
        provider,
        model,
        prepared.endpoint_path,
        recording.LLM_INFERENCE_RESULT_SUCCESS,
        inference_time,
    )
    if run.inference_span.is_recording():
        set_span_attributes(
            run.inference_span,
            llm_inference_span_attributes(
                run.accumulator.turn_summary,
                prepared.settings.model,
                prepared.settings.provider,
                inference_time,
            ),
        )
    completed_at = datetime.now(UTC)
    response_text = run.projector.final_response.output_text
    shield_refusal = shield_refusal_of(run.accumulator.outcome)
    if shield_refusal is not None:
        queue_blocked_event(prepared, completed_at, shield_refusal)
    else:
        queue_completed_event(
            prepared, run.accumulator.turn_summary, completed_at, response_text
        )
