"""Tests for the Responses API streaming event JSON contract."""

import json
from typing import Final

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from responses.models import (
    ResponseCompletedEvent,
    ResponseFailedEvent,
    ResponseOutputItemAddedEvent,
    ResponseOutputTextDeltaEvent,
    ResponseStreamEvent,
)

STREAM_EVENT_ADAPTER: Final[TypeAdapter[ResponseStreamEvent]] = TypeAdapter(
    ResponseStreamEvent
)
RESPONSE_PAYLOAD: Final[dict[str, object]] = {
    "created_at": 1704067200,
    "id": "resp_1",
    "model": "example-model",
    "object": "response",
    "output": [],
    "available_quotas": {"tokens": 100},
}


@pytest.mark.parametrize(
    ("payload", "event_class"),
    [
        pytest.param(
            {
                "type": "response.output_text.delta",
                "delta": "Hello",
                "content_index": 0,
                "item_id": "msg_1",
                "output_index": 0,
                "sequence_number": 2,
            },
            ResponseOutputTextDeltaEvent,
            id="text-delta",
        ),
        pytest.param(
            {
                "type": "response.output_item.added",
                "response_id": "resp_1",
                "item": {
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "get_weather",
                    "arguments": '{"city":"Berlin"}',
                },
                "output_index": 1,
                "sequence_number": 3,
            },
            ResponseOutputItemAddedEvent,
            id="function-call",
        ),
        pytest.param(
            {
                "type": "response.completed",
                "sequence_number": 4,
                "response": {
                    **RESPONSE_PAYLOAD,
                    "status": "completed",
                    "output_text": "Hello",
                },
            },
            ResponseCompletedEvent,
            id="completed",
        ),
        pytest.param(
            {
                "type": "response.failed",
                "sequence_number": 4,
                "response": {
                    **RESPONSE_PAYLOAD,
                    "status": "failed",
                    "output_text": "",
                    "error": {"code": "server_error", "message": "Backend unavailable"},
                },
            },
            ResponseFailedEvent,
            id="failed",
        ),
    ],
)
def test_stream_event_round_trip(
    payload: dict[str, object], event_class: type[BaseModel]
) -> None:
    """Select the event class by type and preserve the provided fields in JSON."""
    event = STREAM_EVENT_ADAPTER.validate_json(json.dumps(payload))

    assert isinstance(event, event_class)
    assert (
        json.loads(STREAM_EVENT_ADAPTER.dump_json(event, exclude_unset=True)) == payload
    )


@pytest.mark.parametrize(
    ("payload", "error_type", "location"),
    [
        pytest.param(
            {"type": "response.unknown", "sequence_number": 1},
            "union_tag_invalid",
            (),
            id="unknown-event-type",
        ),
        pytest.param(
            {
                "type": "response.output_text.delta",
                "content_index": 0,
                "item_id": "msg_1",
                "output_index": 0,
                "sequence_number": 2,
            },
            "missing",
            ("response.output_text.delta", "delta"),
            id="missing-delta",
        ),
    ],
)
def test_invalid_stream_event_json(
    payload: dict[str, object], error_type: str, location: tuple[str, ...]
) -> None:
    """Reject unknown event types and incomplete payloads."""
    with pytest.raises(ValidationError) as exc_info:
        STREAM_EVENT_ADAPTER.validate_json(json.dumps(payload))

    (error,) = exc_info.value.errors()
    assert error["type"] == error_type
    assert error["loc"] == location
