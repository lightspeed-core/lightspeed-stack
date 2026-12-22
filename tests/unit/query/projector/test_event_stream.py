"""Unit tests for QueryEventStream streaming encode and consume paths."""

import json
from collections.abc import AsyncIterator
from typing import Any, Optional

import pytest
from fastapi import HTTPException
from pydantic import AnyUrl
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

from constants import DEFAULT_REFUSAL_RESPONSE, MEDIA_TYPE_JSON, MEDIA_TYPE_TEXT
from models.common.agents import AgentRunDeps, AgentTurnAccumulator
from models.common.turn_summary import ReferencedDocument, TurnSummary
from query.projector import QueryEventStream
from utils.tiered_compaction import CompactionStartedEvent
from utils.token_counter import TokenCounter

CONVERSATION_ID = "123e4567-e89b-12d3-a456-426614174000"
REQUEST_ID = "req-1"


def _stream(
    media_type: str = MEDIA_TYPE_JSON,
    *,
    context_status: str = "full",
    endpoint_path: str = "/v1/streaming_query",
    available_quotas: Optional[dict[str, int]] = None,
) -> QueryEventStream:
    """Build a projector for one turn."""
    return QueryEventStream(
        request_id=REQUEST_ID,
        media_type=media_type,
        model_id="openai/gpt-x",
        endpoint_path=endpoint_path,
        run_deps=AgentRunDeps(context_status=context_status),  # type: ignore[arg-type]
        available_quotas={} if available_quotas is None else available_quotas,
        state=AgentTurnAccumulator(
            vector_store_ids=[],
            rag_id_mapping={},
            turn_summary=TurnSummary(),
            conversation_id=CONVERSATION_ID,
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


async def _project(stream: QueryEventStream, items: list[Any]) -> list[str]:
    """Run the native events through the projector and return the encoded lines."""
    return [
        line
        async for line in stream.encode_stream(stream.transform_stream(_events(items)))
    ]


def _parsed(lines: list[str]) -> list[dict[str, Any]]:
    """Parse SSE data lines."""
    return [
        json.loads(line.removeprefix("data: ").strip())
        for line in lines
        if line.strip()
    ]


def _event_names(events: list[dict[str, Any]]) -> list[str]:
    """Return wire event names in order."""
    return [e["event"] for e in events]


def _events_named(events: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    """Filter parsed events by name."""
    return [e for e in events if e["event"] == name]


@pytest.fixture(name="patch_usage")
def patch_usage_fixture(mocker: MockerFixture) -> None:
    """Stub usage extraction so token counts match run_result mocks."""

    def _extract(usage: RunUsage, _model: str, _endpoint: str) -> TokenCounter:
        return TokenCounter(
            input_tokens=usage.input_tokens, output_tokens=usage.output_tokens
        )

    mocker.patch(
        "query.projector.event_stream.extract_agent_token_usage",
        side_effect=_extract,
    )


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
    assert [e["event"] for e in events] == [
        "start",
        "token",
        "token",
        "turn_complete",
        "end",
    ]
    assert events[0]["data"] == {
        "conversation_id": CONVERSATION_ID,
        "request_id": REQUEST_ID,
    }
    wire_tokens = [
        (e["data"]["id"], e["data"]["token"])
        for e in events
        if e["event"] in ("token", "turn_complete")
    ]
    assert wire_tokens == [(0, "Hel"), (1, "lo"), (2, "Hello")]
    assert stream.state.turn_summary.llm_response == "Hello"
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
    assert lines == ["", "Hi", "", ""]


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
    events = _parsed(lines)
    assert (
        next(e for e in events if e["event"] == "turn_complete")["data"]["token"]
        == "No."
    )

    stream = _stream()
    lines = await _project(
        stream,
        [
            AgentRunResultEvent(
                result=_run_result(mocker, content="", finish_reason="content_filter")
            )
        ],
    )
    events = _parsed(lines)
    assert (
        next(e for e in events if e["event"] == "turn_complete")["data"]["token"]
        == DEFAULT_REFUSAL_RESPONSE
    )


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
async def test_tool_call_part_and_return_project_as_today(
    mocker: MockerFixture,
) -> None:
    """A completed tool-call part and the tool's return become tool_call and tool_result."""
    stream = _stream()
    call = ToolCallPart(tool_name="fn", args={"x": 1}, tool_call_id="call-1")
    lines = await _project(
        stream,
        [
            PartStartEvent(index=0, part=call),
            PartEndEvent(index=0, part=call),
            FunctionToolCallEvent(part=call),
            FunctionToolResultEvent(
                part=ToolReturnPart(
                    tool_name="fn", content={"ok": True}, tool_call_id="call-1"
                )
            ),
            PartStartEvent(index=1, part=TextPart(content="Answer")),
            PartEndEvent(index=1, part=TextPart(content="Answer")),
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
        "end",
    ]
    assert events[1]["data"]["id"] == "call-1"
    assert events[1]["data"]["name"] == "fn"
    assert events[2]["data"]["id"] == "call-1"
    assert [call.id for call in stream.state.turn_summary.tool_calls] == ["call-1"]
    assert [res.id for res in stream.state.turn_summary.tool_results] == ["call-1"]
    # The result is recorded in round 1; the text that follows opens round 2.
    assert stream.state.turn_summary.tool_results[0].round == 1
    assert stream.state.tool_round == 2


@pytest.mark.asyncio
async def test_tool_call_is_emitted_once_per_call(mocker: MockerFixture) -> None:
    """Two tool calls of one response are two tool_call events, each emitted once."""
    stream = _stream()
    first = ToolCallPart(tool_name="fn", args={"x": 1}, tool_call_id="call-1")
    second = ToolCallPart(tool_name="fn", args={"x": 2}, tool_call_id="call-2")
    lines = await _project(
        stream,
        [
            PartEndEvent(index=0, part=first),
            PartEndEvent(index=1, part=second),
            FunctionToolCallEvent(part=first),
            FunctionToolCallEvent(part=second),
            AgentRunResultEvent(result=_run_result(mocker, content="done")),
        ],
    )
    events = _parsed(lines)
    assert [e["event"] for e in events] == [
        "start",
        "tool_call",
        "tool_call",
        "turn_complete",
        "end",
    ]
    assert [e["data"]["id"] for e in events[1:3]] == ["call-1", "call-2"]


@pytest.mark.asyncio
async def test_native_tool_parts_emit_nothing(mocker: MockerFixture) -> None:
    """Native tool parts are not projected: every tool of the agent is a function tool."""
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
            AgentRunResultEvent(result=_run_result(mocker)),
        ],
    )
    assert [e["event"] for e in _parsed(lines)] == ["start", "turn_complete", "end"]
    assert stream.state.turn_summary.tool_calls == []


async def _events_then_raise(items: list[Any], error: Exception) -> AsyncIterator[Any]:
    """Yield the given native events, then fail the way the run would."""
    for item in items:
        yield item
    raise error


async def _project_failing(
    stream: QueryEventStream, items: list[Any], error: Exception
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
        "end",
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
    assert stream.state.turn_summary.next_chunk_id == 3
    assert stream.state.turn_summary.llm_response.startswith("Partial answer")
    assert stream.cancelled is not None


@pytest.mark.asyncio
async def test_failed_return_of_a_tool_that_ran_is_a_tool_result(
    mocker: MockerFixture,
) -> None:
    """A failed return the tool produced, with the run going on, is reported."""
    stream = _stream()
    call = ToolCallPart(tool_name="fn", args={}, tool_call_id="call-1")
    lines = await _project(
        stream,
        [
            PartEndEvent(index=0, part=call),
            FunctionToolResultEvent(
                part=ToolReturnPart(
                    tool_name="fn",
                    content="no such record",
                    tool_call_id="call-1",
                    outcome="failed",
                )
            ),
            AgentRunResultEvent(result=_run_result(mocker, content="Sorry")),
        ],
    )
    events = _parsed(lines)
    assert [e["event"] for e in events] == [
        "start",
        "tool_call",
        "tool_result",
        "turn_complete",
        "end",
    ]
    assert [res.id for res in stream.state.turn_summary.tool_results] == ["call-1"]


@pytest.mark.asyncio
async def test_synthetic_tool_closeout_on_error_emits_no_tool_result() -> None:
    """A call pydantic-ai closes for us on error is not reported as a tool result."""
    call = ToolCallPart(tool_name="fn", args={}, tool_call_id="call-1")
    lines = await _project_failing(
        _stream(),
        [PartEndEvent(index=0, part=call), FunctionToolCallEvent(part=call)],
        AgentRunError("boom"),
    )
    assert [e["event"] for e in _parsed(lines)] == ["start", "tool_call", "error"]


@pytest.mark.usefixtures("patch_usage")
@pytest.mark.asyncio
async def test_success_end_carries_context_quotas_and_usage(
    mocker: MockerFixture,
) -> None:
    """A stop finish closes with end metadata, not a terminal error."""
    stream = _stream(context_status="compacted", available_quotas={"daily": 3})
    events = _parsed(
        await _project(
            stream,
            [
                PartStartEvent(index=0, part=TextPart(content="Hi")),
                PartEndEvent(index=0, part=TextPart(content="Hi")),
                AgentRunResultEvent(result=_run_result(mocker, content="Hi")),
            ],
        )
    )
    assert _event_names(events) == ["start", "token", "turn_complete", "end"]
    assert _events_named(events, "error") == []
    end_event = _events_named(events, "end")[0]
    assert end_event["available_quotas"] == {"daily": 3}
    end_body = end_event["data"]
    assert end_body["context_status"] == "compacted"
    assert end_body["input_tokens"] == 3
    assert end_body["output_tokens"] == 2
    assert end_body["referenced_documents"] == []


@pytest.mark.usefixtures("patch_usage")
@pytest.mark.asyncio
async def test_success_end_includes_run_dependency_citations(
    mocker: MockerFixture,
) -> None:
    """Citations collected during the run are sent on the end event."""
    stream = _stream()
    shared = ReferencedDocument(
        doc_title="OpenShift Docs",
        doc_url=AnyUrl("https://docs.example.com/page"),
    )
    tool_only = ReferencedDocument(doc_title="Tool Doc")
    stream.run_deps.referenced_documents.append(shared)
    stream.state.turn_summary.referenced_documents.extend([shared, tool_only])
    events = _parsed(
        await _project(
            stream,
            [AgentRunResultEvent(result=_run_result(mocker, content="Hi"))],
        )
    )
    cited = _events_named(events, "end")[0]["data"]["referenced_documents"]
    assert [(doc["doc_title"], doc["doc_url"]) for doc in cited] == [
        ("OpenShift Docs", "https://docs.example.com/page"),
        ("Tool Doc", None),
    ]
    assert [
        (doc.doc_title, str(doc.doc_url) if doc.doc_url else None)
        for doc in stream.state.turn_summary.referenced_documents
    ] == [
        ("OpenShift Docs", "https://docs.example.com/page"),
        ("Tool Doc", None),
    ]


@pytest.mark.usefixtures("patch_usage")
@pytest.mark.asyncio
async def test_length_finish_emits_error_without_end(
    mocker: MockerFixture,
) -> None:
    """Truncated output still gets turn_complete, then error instead of end."""
    events = _parsed(
        await _project(
            _stream(),
            [
                PartStartEvent(index=0, part=TextPart(content="Partial")),
                AgentRunResultEvent(
                    result=_run_result(
                        mocker, content="Partial", finish_reason="length"
                    )
                ),
            ],
        )
    )
    assert "turn_complete" in _event_names(events)
    assert "error" in _event_names(events)
    assert "end" not in _event_names(events)
    assert _events_named(events, "error")[0]["data"]["status_code"] == 413


@pytest.mark.usefixtures("patch_usage")
@pytest.mark.asyncio
async def test_turn_complete_uses_buffered_text_when_response_empty(
    mocker: MockerFixture,
) -> None:
    """When the final model message has no text, turn_complete uses streamed tokens."""
    events = _parsed(
        await _project(
            _stream(),
            [
                PartStartEvent(index=0, part=TextPart(content="only-")),
                PartDeltaEvent(index=0, delta=TextPartDelta(content_delta="stream")),
                AgentRunResultEvent(result=_run_result(mocker, content="")),
            ],
        )
    )
    complete = _events_named(events, "turn_complete")[0]["data"]["token"]
    assert complete == "only-stream"


@pytest.mark.usefixtures("patch_usage")
@pytest.mark.asyncio
async def test_tool_call_finish_emits_end_not_error(
    mocker: MockerFixture,
) -> None:
    """Intermediate tool_call finish reasons still close with end like stop."""
    events = _parsed(
        await _project(
            _stream(),
            [
                AgentRunResultEvent(
                    result=_run_result(mocker, finish_reason="tool_call")
                )
            ],
        )
    )
    assert _event_names(events) == ["start", "turn_complete", "end"]
    assert _events_named(events, "error") == []


@pytest.mark.usefixtures("patch_usage")
@pytest.mark.asyncio
async def test_end_reflects_shared_available_quotas_dict(
    mocker: MockerFixture,
) -> None:
    """End echoes the same quotas dict observe_turn mutates before the result event."""
    quotas: dict[str, int] = {}
    stream = _stream(available_quotas=quotas)
    quotas["daily"] = 42
    events = _parsed(
        await _project(
            stream,
            [AgentRunResultEvent(result=_run_result(mocker, content="ok"))],
        )
    )
    assert _events_named(events, "end")[0]["available_quotas"] == {"daily": 42}


@pytest.mark.usefixtures("patch_usage")
@pytest.mark.asyncio
async def test_denied_tool_return_omitted_from_summary(
    mocker: MockerFixture,
) -> None:
    """Guardrail-denied tool returns must not appear on the wire summary."""
    stream = _stream()
    call = ToolCallPart(tool_name="fn", args={}, tool_call_id="denied-1")
    await _project(
        stream,
        [
            PartEndEvent(index=0, part=call),
            FunctionToolResultEvent(
                part=ToolReturnPart(
                    tool_name="fn",
                    content="blocked",
                    tool_call_id="denied-1",
                    outcome="denied",
                )
            ),
            AgentRunResultEvent(result=_run_result(mocker, content="ok")),
        ],
    )
    assert [c.id for c in stream.state.turn_summary.tool_calls] == ["denied-1"]
    assert stream.state.turn_summary.tool_results == []


@pytest.mark.usefixtures("patch_usage")
@pytest.mark.asyncio
async def test_content_filter_error_maps_to_500(
    mocker: MockerFixture,
) -> None:
    """Content-filter finishes surface a policy error without an end event."""
    events = _parsed(
        await _project(
            _stream(),
            [
                AgentRunResultEvent(
                    result=_run_result(mocker, finish_reason="content_filter")
                )
            ],
        )
    )
    error = _events_named(events, "error")[0]["data"]
    assert error["status_code"] == 500
    assert "content policy" in error["cause"]


@pytest.mark.usefixtures("patch_usage")
@pytest.mark.asyncio
async def test_consume_returns_turn_summary_with_tools_and_usage(
    mocker: MockerFixture,
) -> None:
    """consume drains the stream and returns text, tools, and usage for /v1/query."""
    projector = _stream(endpoint_path="/v1/query")
    summary = await projector.consume(
        _events(
            [
                PartEndEvent(
                    index=0,
                    part=ToolCallPart(
                        tool_name="search",
                        args={"query": "OpenShift"},
                        tool_call_id="s-1",
                    ),
                ),
                PartEndEvent(
                    index=1,
                    part=ToolCallPart(
                        tool_name="fn", args={"x": 1}, tool_call_id="c-1"
                    ),
                ),
                FunctionToolResultEvent(
                    part=ToolReturnPart(
                        tool_name="search", content={"hits": 1}, tool_call_id="s-1"
                    )
                ),
                FunctionToolResultEvent(
                    part=ToolReturnPart(
                        tool_name="fn", content={"ok": True}, tool_call_id="c-1"
                    )
                ),
                PartStartEvent(index=2, part=TextPart(content="Ans")),
                PartDeltaEvent(index=2, delta=TextPartDelta(content_delta="wer")),
                PartEndEvent(index=2, part=TextPart(content="Answer")),
                AgentRunResultEvent(result=_run_result(mocker)),
            ]
        )
    )
    assert summary.llm_response == "Answer"
    assert [call.id for call in summary.tool_calls] == ["s-1", "c-1"]
    assert [res.id for res in summary.tool_results] == ["s-1", "c-1"]
    assert (summary.token_usage.input_tokens, summary.token_usage.output_tokens) == (
        3,
        2,
    )
    assert projector.state.run_result is not None


@pytest.mark.asyncio
async def test_consume_without_run_result_keeps_partial_text_and_no_usage() -> None:
    """Partial native streams produce a summary without success usage."""
    summary = await _stream().consume(
        _events([PartEndEvent(index=0, part=TextPart(content="partial only"))])
    )
    assert summary.llm_response == "partial only"
    assert summary.token_usage.input_tokens == 0
    assert summary.token_usage.output_tokens == 0


@pytest.mark.usefixtures("patch_usage")
@pytest.mark.asyncio
async def test_consume_non_success_finish_raises_http_exception(
    mocker: MockerFixture,
) -> None:
    """Buffered consume fails like legacy /query on non-success finish reasons."""
    with pytest.raises(HTTPException) as exc_info:
        await _stream().consume(
            _events(
                [
                    AgentRunResultEvent(
                        result=_run_result(
                            mocker, content="", finish_reason="content_filter"
                        )
                    )
                ]
            )
        )
    assert exc_info.value.status_code == 500


@pytest.mark.usefixtures("patch_usage")
@pytest.mark.asyncio
async def test_consume_content_filter_raises_after_turn_summary_built(
    mocker: MockerFixture,
) -> None:
    """Refusal text is on the summary, but buffered consume still raises HTTP error."""
    stream = _stream()
    with pytest.raises(HTTPException):
        await stream.consume(
            _events(
                [
                    AgentRunResultEvent(
                        result=_run_result(
                            mocker,
                            content="",
                            finish_reason="content_filter",
                            provider_details={"refusal_response": "Policy block."},
                        )
                    )
                ]
            )
        )
    assert stream.summary.llm_response == "Policy block."


@pytest.mark.usefixtures("patch_usage")
@pytest.mark.asyncio
async def test_stream_and_consume_agree_on_wire_summary(
    mocker: MockerFixture,
) -> None:
    """The same native sequence must build the same wire summary both ways."""
    native_items = [
        PartEndEvent(
            index=0,
            part=ToolCallPart(tool_name="alpha", args={"q": 1}, tool_call_id="a1"),
        ),
        FunctionToolResultEvent(
            part=ToolReturnPart(tool_name="alpha", content="ok", tool_call_id="a1")
        ),
        PartStartEvent(index=1, part=TextPart(content="Z")),
        PartEndEvent(index=1, part=TextPart(content="Z")),
        AgentRunResultEvent(result=_run_result(mocker, content="Z")),
    ]
    streamed = _stream()
    await _project(streamed, native_items)
    consumed = await _stream().consume(_events(native_items))
    wire = streamed.state.turn_summary
    assert consumed.llm_response == wire.llm_response
    assert [c.id for c in consumed.tool_calls] == [c.id for c in wire.tool_calls]
    assert [r.id for r in consumed.tool_results] == [r.id for r in wire.tool_results]
