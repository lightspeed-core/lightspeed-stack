"""Unit tests for the streaming-query projector (LCORE-4724)."""

import json
from collections.abc import AsyncIterator
from typing import Any, Optional

import pytest
from pydantic_ai import AgentRunError, AgentRunResultEvent
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import (
    FinishReason,
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelResponse,
    NativeToolCallPart,
    NativeToolReturnPart,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.native_tools import WebSearchTool
from pydantic_ai.usage import RunUsage
from pytest_mock import MockerFixture

from constants import MEDIA_TYPE_JSON, MEDIA_TYPE_TEXT
from models.common.agents import AgentTurnAccumulator
from models.common.turn_summary import TurnSummary
from query.projector import StreamingQueryEventStream
from query.projector.event_stream import DEFAULT_REFUSAL_RESPONSE
from utils.tiered_compaction import CompactionStartedEvent

CONVERSATION_ID = "123e4567-e89b-12d3-a456-426614174000"
REQUEST_ID = "req-1"


def _stream(media_type: str = MEDIA_TYPE_JSON) -> StreamingQueryEventStream:
    """Build a projector for one turn."""
    return StreamingQueryEventStream(
        conversation_id=CONVERSATION_ID,
        request_id=REQUEST_ID,
        media_type=media_type,
        model_id="openai/gpt-x",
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


@pytest.mark.asyncio
async def test_native_tool_call_and_return_project_as_today(
    mocker: MockerFixture,
) -> None:
    """A web search call and its return become tool_call and tool_result, recorded on the turn."""
    stream = _stream()
    lines = await _project(
        stream,
        [
            PartEndEvent(
                index=0,
                part=NativeToolCallPart(
                    tool_name=WebSearchTool.kind,
                    args={"query": "OpenShift"},
                    tool_call_id="ws-1",
                ),
            ),
            PartStartEvent(
                index=1,
                part=NativeToolReturnPart(
                    tool_name=WebSearchTool.kind,
                    tool_call_id="ws-1",
                    content={"status": "success"},
                ),
            ),
            PartStartEvent(index=2, part=TextPart(content="Answer")),
            PartEndEvent(index=2, part=TextPart(content="Answer")),
            AgentRunResultEvent(result=_run_result(mocker, content="Answer")),
        ],
    )
    events = _parsed(lines)
    assert [e["event"] for e in events] == [
        "start",
        "tool_call",
        "tool_result",
        "token",
        "turn_complete",
    ]
    assert events[1]["data"]["id"] == "ws-1"
    assert events[2]["data"]["id"] == "ws-1"
    assert [call.id for call in stream.state.turn_summary.tool_calls] == ["ws-1"]
    assert [res.id for res in stream.state.turn_summary.tool_results] == ["ws-1"]


@pytest.mark.asyncio
async def test_function_tool_call_and_result_project_as_today(
    mocker: MockerFixture,
) -> None:
    """A function tool the agent dispatched becomes tool_call and tool_result."""
    stream = _stream()
    call = ToolCallPart(tool_name="fn", args={"x": 1}, tool_call_id="call-1")
    lines = await _project(
        stream,
        [
            FunctionToolCallEvent(part=call),
            FunctionToolResultEvent(
                part=ToolReturnPart(
                    tool_name="fn", content={"ok": True}, tool_call_id="call-1"
                )
            ),
            AgentRunResultEvent(result=_run_result(mocker, content="done")),
        ],
    )
    events = _parsed(lines)
    assert [e["event"] for e in events] == [
        "start",
        "tool_call",
        "tool_result",
        "turn_complete",
    ]
    assert events[1]["data"]["name"] == "fn"
    assert stream.state.tool_round == 1
    assert stream.state.round_increment_pending is True


@pytest.mark.asyncio
async def test_unknown_native_tool_is_skipped(mocker: MockerFixture) -> None:
    """A native tool the projector does not know emits nothing, as today."""
    mocker.patch("utils.agents.tool_processor.logger.warning")
    stream = _stream()
    lines = await _project(
        stream,
        [
            PartEndEvent(
                index=0,
                part=NativeToolCallPart(tool_name="unknown", args={}, tool_call_id="u"),
            ),
            PartStartEvent(
                index=1,
                part=NativeToolReturnPart(
                    tool_name="unknown", tool_call_id="u", content={"status": "ok"}
                ),
            ),
            AgentRunResultEvent(result=_run_result(mocker)),
        ],
    )
    assert [e["event"] for e in _parsed(lines)] == ["start", "turn_complete"]


async def _events_then_raise(items: list[Any], error: Exception) -> AsyncIterator[Any]:
    """Yield the given native events, then fail the way the run would."""
    for item in items:
        yield item
    raise error


async def _project_failing(
    stream: StreamingQueryEventStream, items: list[Any], error: Exception
) -> list[str]:
    """Run events that end in *error* through the projector."""
    return [
        line
        async for line in stream.encode_stream(
            stream.transform_stream(_events_then_raise(items, error))
        )
    ]


@pytest.mark.asyncio
async def test_compaction_start_precedes_the_tokens(mocker: MockerFixture) -> None:
    """The capability's start event becomes the public compaction event (LCORE-4693)."""
    lines = await _project(
        _stream(),
        [
            CompactionStartedEvent(message_count=7, target_tokens=500),
            PartStartEvent(index=0, part=TextPart(content="Answer")),
            PartEndEvent(index=0, part=TextPart(content="Answer")),
            AgentRunResultEvent(result=_run_result(mocker, content="Answer")),
        ],
    )
    events = _parsed(lines)
    assert [e["event"] for e in events] == [
        "start",
        "compaction",
        "token",
        "turn_complete",
    ]
    assert events[1]["data"] == {
        "status": "started",
        "conversation_id": CONVERSATION_ID,
    }


@pytest.mark.asyncio
async def test_agent_error_ends_the_stream_with_the_error_event() -> None:
    """An agent failure maps to the error event as today, after the tokens so far."""
    lines = await _project_failing(
        _stream(),
        [PartStartEvent(index=0, part=TextPart(content="Par"))],
        AgentRunError("boom"),
    )
    events = _parsed(lines)
    assert [e["event"] for e in events] == ["start", "token", "error"]
    assert events[2]["data"]["status_code"] == 500
    assert "response" in events[2]["data"]


@pytest.mark.asyncio
async def test_unexpected_error_is_the_generic_internal_error() -> None:
    """An exception the error mapper does not know becomes the generic 500."""
    lines = await _project_failing(_stream(), [], ValueError("odd"))
    events = _parsed(lines)
    assert [e["event"] for e in events] == ["start", "error"]
    assert events[1]["data"]["status_code"] == 500
    assert "odd" not in json.dumps(events[1])


@pytest.mark.asyncio
async def test_cancelled_run_ends_with_suffix_and_interrupted() -> None:
    """A run cancelled through its token gets the interruption suffix and the event."""
    stream = _stream()
    lines = await _project_failing(
        stream,
        [
            PartStartEvent(index=0, part=TextPart(content="Partial ")),
            PartDeltaEvent(index=0, delta=TextPartDelta(content_delta="answer")),
        ],
        RunCancelled("cancelled"),
    )
    events = _parsed(lines)
    assert [e["event"] for e in events] == [
        "start",
        "token",
        "token",
        "token",
        "interrupted",
    ]
    assert events[-1]["data"] == {"request_id": REQUEST_ID}
    assert events[-2]["data"]["id"] == 2
    assert stream.state.turn_summary.llm_response.startswith("Partial answer")
    assert stream.cancelled is not None


@pytest.mark.asyncio
async def test_synthetic_tool_closeout_on_error_emits_no_tool_result() -> None:
    """A call pydantic-ai closes for us on error is not reported as a tool result."""
    lines = await _project_failing(
        _stream(),
        [
            FunctionToolCallEvent(
                part=ToolCallPart(tool_name="fn", args={}, tool_call_id="call-1")
            )
        ],
        AgentRunError("boom"),
    )
    assert [e["event"] for e in _parsed(lines)] == ["start", "tool_call", "error"]
