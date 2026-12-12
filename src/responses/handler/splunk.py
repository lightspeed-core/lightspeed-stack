"""Splunk telemetry for the agent-loop Responses handler."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from models.common.turn_summary import TurnSummary
from observability import ResponsesEventData, build_responses_event
from observability.splunk import dispatch_splunk_event

if TYPE_CHECKING:
    from responses.handler.types import PreparedResponsesRun


def _queue_event(  # pylint: disable=too-many-arguments
    prepared: PreparedResponsesRun,
    *,
    response_text: str,
    sourcetype: str,
    inference_time: float,
    input_tokens: int = 0,
    output_tokens: int = 0,
    fire_and_forget: bool = False,
) -> None:
    """Build and dispatch a Responses Splunk event from prepared run state.

    Args:
        prepared: Resolved state for the run.
        response_text: Assistant, refusal, or exception name for Splunk.
        sourcetype: Splunk sourcetype for the event.
        inference_time: Request processing duration in seconds.
        input_tokens: Prompt tokens consumed, when known.
        output_tokens: Completion tokens produced, when known.
        fire_and_forget: When True, dispatch without waiting for delivery.

    """
    if not fire_and_forget and prepared.background_tasks is None:
        return
    event = build_responses_event(
        ResponsesEventData(
            input_text=prepared.input_text,
            response_text=response_text,
            conversation_id=prepared.original_request.conversation,
            model=prepared.settings.model_id,
            org_id=prepared.rh_identity_context[0],
            system_id=prepared.rh_identity_context[1],
            inference_time=inference_time,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            user_agent=prepared.user_agent,
        )
    )
    dispatch_splunk_event(
        event,
        sourcetype,
        background_tasks=prepared.background_tasks,
        fire_and_forget=fire_and_forget,
    )


def queue_error_event(prepared: PreparedResponsesRun, error: Exception) -> None:
    """Queue fire-and-forget Splunk telemetry for a run error."""
    _queue_event(
        prepared,
        response_text=type(error).__name__,
        sourcetype="responses_error",
        inference_time=(datetime.now(UTC) - prepared.started_at).total_seconds(),
        fire_and_forget=True,
    )


def queue_blocked_event(
    prepared: PreparedResponsesRun,
    completed_at: datetime,
    response_text: str,
) -> None:
    """Queue Splunk telemetry for a shield-blocked run."""
    _queue_event(
        prepared,
        response_text=response_text,
        sourcetype="responses_shield_blocked",
        inference_time=(completed_at - prepared.started_at).total_seconds(),
    )


def queue_completed_event(
    prepared: PreparedResponsesRun,
    turn_summary: TurnSummary,
    completed_at: datetime,
    response_text: str,
) -> None:
    """Queue Splunk telemetry for a completed run."""
    _queue_event(
        prepared,
        response_text=response_text,
        sourcetype="responses_completed",
        inference_time=(completed_at - prepared.started_at).total_seconds(),
        input_tokens=turn_summary.token_usage.input_tokens,
        output_tokens=turn_summary.token_usage.output_tokens,
    )
