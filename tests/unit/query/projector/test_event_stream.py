"""Unit tests for the streaming-query projector (LCORE-4724)."""

import json
from collections.abc import AsyncIterator
from typing import Any, Optional

import pytest
from pydantic_ai import AgentRunResultEvent
from pydantic_ai.messages import (
    FinishReason,
    ModelResponse,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
)
from pydantic_ai.usage import RunUsage
from pytest_mock import MockerFixture

from constants import MEDIA_TYPE_JSON, MEDIA_TYPE_TEXT
from models.common.agents import AgentTurnAccumulator
from models.common.turn_summary import TurnSummary
from query.projector import StreamingQueryEventStream
from query.projector.event_stream import DEFAULT_REFUSAL_RESPONSE

CONVERSATION_ID = "123e4567-e89b-12d3-a456-426614174000"
REQUEST_ID = "req-1"


def _stream(media_type: str = MEDIA_TYPE_JSON) -> StreamingQueryEventStream:
    """Build a projector for one turn."""
    return StreamingQueryEventStream(
        conversation_id=CONVERSATION_ID,
        request_id=REQUEST_ID,
        media_type=media_type,
        state=AgentTurnAccumulator(
            vector_store_ids=[], rag_id_mapping={}, turn_summary=TurnSummary()
        ),
    )


def _run_result(
    mocker: MockerFixture,
    *,
    content: str = "Answer",
    response_id: str = "resp-1",
    finish_reason: Optional[FinishReason] = "stop",
    provider_details: Optional[dict[str, Any]] = None,
) -> Any:
    """Build a run result whose response carries the given text and finish reason."""
    result = mocker.MagicMock()
    result.response = ModelResponse(
        parts=[TextPart(content=content)],
        finish_reason=finish_reason,
        provider_response_id=response_id,
        provider_details=provider_details,
    )
    result.usage = RunUsage(input_tokens=3, output_tokens=2, requests=1)
    return result


async def _events(items: list[Any]) -> AsyncIterator[Any]:
    """Yield the given native events."""
    for item in items:
        yield item


async def _project(stream: StreamingQueryEventStream, items: list[Any]) -> list[str]:
    """Run the native events through the projector and return the encoded lines."""
    return [
        line
        async for line in stream.encode_stream(stream.transform_stream(_events(items)))
    ]


def _parsed(lines: list[str]) -> list[dict[str, Any]]:
    """Parse SSE data lines."""
    return [json.loads(line.removeprefix("data: ").strip()) for line in lines]


@pytest.mark.asyncio
async def test_text_turn_matches_todays_contract(mocker: MockerFixture) -> None:
    """start, tokens and turn_complete come out as the endpoint sends them today."""
    stream = _stream()
    lines = await _project(
        stream,
        [
            PartStartEvent(index=0, part=TextPart(content="Hel")),
            PartDeltaEvent(index=0, delta=TextPartDelta(content_delta="lo")),
            PartEndEvent(index=0, part=TextPart(content="Hello")),
            AgentRunResultEvent(result=_run_result(mocker, content="Hello")),
        ],
    )
    events = _parsed(lines)
    assert [e["event"] for e in events] == ["start", "token", "token", "turn_complete"]
    assert events[0]["data"] == {
        "conversation_id": CONVERSATION_ID,
        "request_id": REQUEST_ID,
    }
    assert [(e["data"]["id"], e["data"]["token"]) for e in events[1:]] == [
        (0, "Hel"),
        (1, "lo"),
        (2, "Hello"),
    ]
    assert stream.state.turn_summary.llm_response == "Hello"
    assert stream.state.turn_summary.id == "resp-1"
    assert stream.state.turn_summary.next_chunk_id == 3
    assert stream.state.run_result is not None


@pytest.mark.asyncio
async def test_text_media_type_sends_the_tokens_only(mocker: MockerFixture) -> None:
    """A text/plain client gets the token text and nothing else."""
    lines = await _project(
        _stream(MEDIA_TYPE_TEXT),
        [
            PartStartEvent(index=0, part=TextPart(content="Hi")),
            PartEndEvent(index=0, part=TextPart(content="Hi")),
            AgentRunResultEvent(result=_run_result(mocker, content="Hi")),
        ],
    )
    assert lines == ["", "Hi", ""]


@pytest.mark.asyncio
async def test_refusal_replaces_the_final_text(mocker: MockerFixture) -> None:
    """A content-filter finish reports the refusal text, or the default one."""
    stream = _stream()
    lines = await _project(
        stream,
        [
            AgentRunResultEvent(
                result=_run_result(
                    mocker,
                    content="",
                    finish_reason="content_filter",
                    provider_details={"refusal_response": "No."},
                )
            )
        ],
    )
    assert _parsed(lines)[-1]["data"]["token"] == "No."

    stream = _stream()
    lines = await _project(
        stream,
        [
            AgentRunResultEvent(
                result=_run_result(mocker, content="", finish_reason="content_filter")
            )
        ],
    )
    assert _parsed(lines)[-1]["data"]["token"] == DEFAULT_REFUSAL_RESPONSE


@pytest.mark.asyncio
async def test_text_end_without_content_folds_the_streamed_chunks(
    mocker: MockerFixture,
) -> None:
    """A text part that ends without content keeps what was streamed, as today."""
    stream = _stream()
    await _project(
        stream,
        [
            PartStartEvent(index=0, part=TextPart(content="a")),
            PartDeltaEvent(index=0, delta=TextPartDelta(content_delta="b")),
            PartEndEvent(index=0, part=TextPart(content="")),
            AgentRunResultEvent(result=_run_result(mocker, content="ab")),
        ],
    )
    assert stream.state.turn_summary.llm_response == "ab\n\n"
    assert not stream.state.text_parts
