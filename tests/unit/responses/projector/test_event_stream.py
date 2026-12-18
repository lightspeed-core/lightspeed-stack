# pylint: disable=too-many-lines
"""Tests for OpenResponsesEventStream PAI → OpenResponses projection."""

from collections.abc import AsyncIterator, Sequence
from typing import Any, cast

from pydantic_ai.exceptions import ContentFilterError, RunCancelled
from pydantic_ai.messages import (
    DeferredToolRequestsEvent,
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelMessage,
    ModelResponse,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    RetryPromptPart,
    TextPart,
    TextPartDelta,
    ThinkingPart,
    ThinkingPartDelta,
    ToolCallPart,
    ToolCallPartDelta,
    ToolReturnPart,
)
from pydantic_ai.run import AgentRunResult, AgentRunResultEvent
from pydantic_ai.tools import DeferredToolRequests
from pydantic_ai.ui import NativeEvent

from knowledge.types import KnowledgeChunk, KnowledgeDocument, KnowledgeMatch
from responses.models.content import OutputTextPart, RefusalPart
from responses.models.events import (
    ResponseCompletedEvent,
    ResponseContentPartAddedEvent,
    ResponseContentPartDoneEvent,
    ResponseFailedEvent,
    ResponseFunctionCallArgumentsDeltaEvent,
    ResponseFunctionCallArgumentsDoneEvent,
    ResponseIncompleteEvent,
    ResponseMcpCallArgumentsDeltaEvent,
    ResponseOutputItemAddedEvent,
    ResponseOutputItemDoneEvent,
    ResponseOutputTextDeltaEvent,
    ResponseReasoningTextDeltaEvent,
    ResponseStreamEvent,
)
from responses.models.items import (
    FileSearchToolCall,
    FunctionToolCall,
    McpCall,
    ReasoningItem,
    ResponseMessage,
)
from responses.models.response import ResponseObject
from responses.projector import OpenResponsesEventStream, ProjectionPolicy


def _stream(policy: ProjectionPolicy | None = None) -> OpenResponsesEventStream:
    """Build a projector with stable identity fields for assertions."""
    return OpenResponsesEventStream(
        response=ResponseObject(
            id="resp_test",
            model="openai/test",
            created_at=1700000000,
            conversation="conv_test",
            status="in_progress",
            output=[],
            available_quotas={},
            output_text="",
        ),
        policy=policy or ProjectionPolicy(available_quotas={"user": 100}),
    )


async def _native(*events: NativeEvent) -> AsyncIterator[NativeEvent]:
    """Yield synthetic PAI events in order."""
    for event in events:
        yield event


async def _project(
    events: Sequence[NativeEvent],
    policy: ProjectionPolicy | None = None,
) -> tuple[OpenResponsesEventStream, list[ResponseStreamEvent]]:
    """Run transform_stream over synthetic PAI events."""
    stream = _stream(policy)
    projected: list[ResponseStreamEvent] = []
    async for event in stream.transform_stream(_native(*events)):
        projected.append(event)
    return stream, projected


async def _project_raised(
    error: Exception,
    events: Sequence[NativeEvent] = (),
    policy: ProjectionPolicy | None = None,
) -> tuple[OpenResponsesEventStream, list[ResponseStreamEvent]]:
    """Run transform_stream over events that end in a native exception."""

    async def failing() -> AsyncIterator[NativeEvent]:
        for event in events:
            yield event
        raise error

    stream = _stream(policy)
    projected: list[ResponseStreamEvent] = []
    async for event in stream.transform_stream(failing()):
        projected.append(event)
    return stream, projected


def _run_result(output: Any = "done") -> AgentRunResultEvent:
    """Terminal PAI run-result event."""
    return AgentRunResultEvent(result=AgentRunResult(output=output))


def _run_result_with_finish(
    *,
    finish_reason: str,
    output: str = "",
    provider_details: dict[str, str] | None = None,
) -> AgentRunResultEvent:
    """Terminal run-result event with a model finish reason."""
    run = AgentRunResult(output=output or finish_reason)
    run._state.message_history = cast(  # pylint: disable=protected-access
        list[ModelMessage],
        [
            ModelResponse(
                parts=[],
                finish_reason=finish_reason,  # type: ignore[arg-type]
                provider_details=provider_details,
            )
        ],
    )
    return AgentRunResultEvent(result=run)


def _event_types(events: Sequence[ResponseStreamEvent]) -> list[str]:
    """Return projected event type strings."""
    return [event.type for event in events]


def _assert_sequence(
    events: Sequence[ResponseStreamEvent], expected: list[str]
) -> None:
    """Require the full SSE type list and monotonic sequence numbers."""
    assert _event_types(events) == expected
    assert [event.sequence_number for event in events] == list(range(len(events)))


class TestBasicSequences:
    """Each case is one complete PAI stream projected to OpenResponses SSE."""

    async def test_content_filter_error_streams_refusal(self) -> None:
        """Empty native content filters raise ContentFilterError, not a run result."""
        _, events = await _project_raised(
            ContentFilterError("Content filter triggered. Refusal: 'blocked'")
        )
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.output_item.added",
                "response.content_part.added",
                "response.refusal.delta",
                "response.refusal.done",
                "response.content_part.done",
                "response.output_item.done",
                "response.completed",
            ],
        )
        completed = events[-1]
        assert isinstance(completed, ResponseCompletedEvent)
        assert completed.response.status == "completed"
        assert (
            completed.response.output_text
            == "Content filter triggered. Refusal: 'blocked'"
        )
        added = events[2]
        part_added = events[3]
        part_done = events[6]
        done = events[-2]
        assert isinstance(added, ResponseOutputItemAddedEvent)
        assert isinstance(added.item, ResponseMessage)
        assert added.item.content == []
        assert added.item.status == "in_progress"
        assert isinstance(part_added, ResponseContentPartAddedEvent)
        assert isinstance(part_added.part, RefusalPart)
        assert part_added.part.refusal == ""
        assert isinstance(part_done, ResponseContentPartDoneEvent)
        assert isinstance(part_done.part, RefusalPart)
        assert part_done.part.refusal == "Content filter triggered. Refusal: 'blocked'"
        assert isinstance(done, ResponseOutputItemDoneEvent)
        assert isinstance(done.item, ResponseMessage)
        assert done.item.status == "completed"
        assert isinstance(done.item.content, list)
        assert isinstance(done.item.content[0], RefusalPart)
        refusal_text = "Content filter triggered. Refusal: 'blocked'"
        assert done.item.content[0].refusal == refusal_text
        message = completed.response.output[0]
        assert message.type == "message"
        assert isinstance(message.content, list)
        assert isinstance(message.content[0], RefusalPart)
        assert message.content[0].refusal == refusal_text

    async def test_content_filter_error_after_commentary_streams_refusal(self) -> None:
        """A later ContentFilterError still emits a refusal after earlier text."""
        part = TextPart(content="I'll look that up.")
        _, events = await _project_raised(
            ContentFilterError("Content filter triggered."),
            events=[
                PartStartEvent(index=0, part=part),
                PartEndEvent(index=0, part=part),
            ],
        )
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.output_item.added",
                "response.content_part.added",
                "response.output_text.delta",
                "response.output_text.done",
                "response.content_part.done",
                "response.output_item.done",
                "response.output_item.added",
                "response.content_part.added",
                "response.refusal.delta",
                "response.refusal.done",
                "response.content_part.done",
                "response.output_item.done",
                "response.completed",
            ],
        )
        completed = events[-1]
        assert isinstance(completed, ResponseCompletedEvent)
        assert completed.response.status == "completed"
        assert [item.type for item in completed.response.output] == [
            "message",
            "message",
        ]
        commentary = completed.response.output[0]
        refusal = completed.response.output[1]
        assert isinstance(commentary, ResponseMessage)
        assert isinstance(commentary.content, list)
        assert isinstance(commentary.content[0], OutputTextPart)
        assert commentary.content[0].text == "I'll look that up."
        assert isinstance(refusal, ResponseMessage)
        assert isinstance(refusal.content, list)
        assert isinstance(refusal.content[0], RefusalPart)
        filter_message = "Content filter triggered."
        assert refusal.content[0].refusal == filter_message
        assert completed.response.output_text == f"I'll look that up.{filter_message}"

    async def test_content_filter_after_text_completes(self) -> None:
        """Partial text plus content_filter completes without a refusal item."""
        part = TextPart(content="Hello")
        _, events = await _project(
            [
                PartStartEvent(index=0, part=part),
                PartEndEvent(index=0, part=part),
                _run_result_with_finish(finish_reason="content_filter", output="Hello"),
            ]
        )
        assert "response.refusal.delta" not in _event_types(events)
        completed = events[-1]
        assert isinstance(completed, ResponseCompletedEvent)
        assert completed.response.status == "completed"
        assert completed.response.output_text == "Hello"

    async def test_unexpected_error_fails(self) -> None:
        """Non-filter stream errors emit response.failed."""
        _, events = await _project_raised(RuntimeError("upstream exploded"))
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.failed",
            ],
        )
        failed = events[-1]
        assert isinstance(failed, ResponseFailedEvent)
        assert failed.response.status == "failed"
        assert failed.response.error is not None
        assert failed.response.error.code == "server_error"
        assert failed.response.error.message == "upstream exploded"

    async def test_error_closes_undispatched_tool(self) -> None:
        """An error after tool-call start emits output_item.done with failed status."""
        part = ToolCallPart(
            tool_name="get_weather",
            args='{"city": "Boston"}',
            tool_call_id="call_weather",
        )
        _, events = await _project_raised(
            RuntimeError("upstream exploded"),
            events=[PartStartEvent(index=0, part=part)],
        )
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.output_item.added",
                "response.function_call_arguments.delta",
                "response.function_call_arguments.done",
                "response.output_item.done",
                "response.failed",
            ],
        )
        done = events[-2]
        failed = events[-1]
        assert isinstance(done, ResponseOutputItemDoneEvent)
        assert isinstance(done.item, FunctionToolCall)
        assert done.item.status == "failed"
        assert isinstance(failed, ResponseFailedEvent)

    async def test_content_filter_closes_undispatched_tool(self) -> None:
        """ContentFilterError still closes an undispatched tool before refusal."""
        part = ToolCallPart(
            tool_name="get_weather",
            args='{"city": "Boston"}',
            tool_call_id="call_weather",
        )
        _, events = await _project_raised(
            ContentFilterError("Content filter triggered."),
            events=[PartStartEvent(index=0, part=part)],
        )
        assert _event_types(events)[:6] == [
            "response.created",
            "response.in_progress",
            "response.output_item.added",
            "response.function_call_arguments.delta",
            "response.function_call_arguments.done",
            "response.output_item.done",
        ]
        assert "response.refusal.delta" in _event_types(events)
        done = events[5]
        assert isinstance(done, ResponseOutputItemDoneEvent)
        assert isinstance(done.item, FunctionToolCall)
        assert done.item.status == "failed"
        completed = events[-1]
        assert isinstance(completed, ResponseCompletedEvent)

    async def test_cancel_closes_undispatched_tool(self) -> None:
        """Cancellation emits output_item.done with incomplete status."""
        part = ToolCallPart(
            tool_name="get_weather",
            args='{"city": "Boston"}',
            tool_call_id="call_weather",
        )
        _, events = await _project_raised(
            RunCancelled("run cancelled"),
            events=[PartStartEvent(index=0, part=part)],
        )
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.output_item.added",
                "response.function_call_arguments.delta",
                "response.function_call_arguments.done",
                "response.output_item.done",
                "response.incomplete",
            ],
        )
        done = events[-2]
        incomplete = events[-1]
        assert isinstance(done, ResponseOutputItemDoneEvent)
        assert isinstance(done.item, FunctionToolCall)
        assert done.item.status == "incomplete"
        assert isinstance(incomplete, ResponseIncompleteEvent)
        assert incomplete.response.status == "incomplete"

    async def test_cancel_after_dispatch_marks_tool_incomplete(self) -> None:
        """A synthetic interrupted result after dispatch is incomplete, not failed."""
        part = ToolCallPart(
            tool_name="get_weather",
            args='{"city": "Boston"}',
            tool_call_id="call_weather",
        )
        _, events = await _project_raised(
            RunCancelled("run cancelled"),
            events=[
                PartStartEvent(index=0, part=part),
                PartEndEvent(index=0, part=part),
                FunctionToolCallEvent(part),
            ],
        )
        done = next(
            event for event in events if isinstance(event, ResponseOutputItemDoneEvent)
        )
        incomplete = events[-1]
        assert isinstance(done.item, FunctionToolCall)
        assert done.item.status == "incomplete"
        assert isinstance(incomplete, ResponseIncompleteEvent)
        assert "response.failed" not in _event_types(events)

    async def test_cancel_after_dispatch_marks_file_search_incomplete(self) -> None:
        """Interrupted search_knowledge is incomplete and does not emit .completed."""
        part = ToolCallPart(
            tool_name="search_knowledge",
            args={"query": "pods"},
            tool_call_id="call_rag",
        )
        _, events = await _project_raised(
            RunCancelled("run cancelled"),
            events=[
                PartStartEvent(index=0, part=part),
                PartEndEvent(index=0, part=part),
                FunctionToolCallEvent(part),
            ],
        )
        done = next(
            event for event in events if isinstance(event, ResponseOutputItemDoneEvent)
        )
        assert isinstance(done.item, FileSearchToolCall)
        assert done.item.status == "incomplete"
        assert "response.file_search_call.completed" not in _event_types(events)

    async def test_text_part(self) -> None:
        """Consecutive TextParts merge into one message; PartStart is the first delta."""
        first_start = TextPart(content="Hel")
        first_end = TextPart(content="Hello")
        second = TextPart(content=" world")
        _, events = await _project(
            [
                PartStartEvent(index=0, part=first_start),
                PartDeltaEvent(index=0, delta=TextPartDelta(content_delta="lo")),
                PartEndEvent(index=0, part=first_end, next_part_kind="text"),
                PartStartEvent(index=1, part=second, previous_part_kind="text"),
                PartEndEvent(index=1, part=second),
                _run_result("Hello world"),
            ]
        )
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.output_item.added",
                "response.content_part.added",
                "response.output_text.delta",
                "response.output_text.delta",
                "response.output_text.delta",
                "response.output_text.done",
                "response.content_part.done",
                "response.output_item.done",
                "response.completed",
            ],
        )
        deltas = [
            event.delta
            for event in events
            if isinstance(event, ResponseOutputTextDeltaEvent)
        ]
        assert deltas == ["Hel", "lo", " world"]
        added = events[2]
        done = events[-2]
        assert isinstance(added, ResponseOutputItemAddedEvent)
        assert isinstance(added.item, ResponseMessage)
        assert added.item.content == []
        assert isinstance(done, ResponseOutputItemDoneEvent)
        assert isinstance(done.item, ResponseMessage)
        assert isinstance(done.item.content, list)
        assert isinstance(done.item.content[0], OutputTextPart)
        assert done.item.content[0].text == "Hello world"
        completed = events[-1]
        assert isinstance(completed, ResponseCompletedEvent)
        assert completed.response.output_text == "Hello world"
        assert [item.type for item in completed.response.output] == ["message"]

    async def test_thinking_part(self) -> None:
        """Consecutive ThinkingParts merge into one reasoning item."""
        first_start = ThinkingPart(content="I'll ", id="rs_1")
        first_end = ThinkingPart(content="I'll search.", id="rs_1")
        second = ThinkingPart(content=" Then call Jira.")
        _, events = await _project(
            [
                PartStartEvent(index=0, part=first_start),
                PartDeltaEvent(
                    index=0,
                    delta=ThinkingPartDelta(content_delta="search."),
                ),
                PartEndEvent(index=0, part=first_end, next_part_kind="thinking"),
                PartStartEvent(index=1, part=second, previous_part_kind="thinking"),
                PartEndEvent(index=1, part=second),
                _run_result("done"),
            ]
        )
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.output_item.added",
                "response.content_part.added",
                "response.reasoning_text.delta",
                "response.reasoning_text.delta",
                "response.reasoning_text.delta",
                "response.reasoning_text.done",
                "response.content_part.done",
                "response.output_item.done",
                "response.completed",
            ],
        )
        added = events[2]
        done = events[-2]
        assert isinstance(added, ResponseOutputItemAddedEvent)
        assert isinstance(added.item, ReasoningItem)
        assert added.item.id is not None
        assert added.item.id.startswith("rs_")
        assert added.item.content == []
        assert isinstance(done, ResponseOutputItemDoneEvent)
        assert isinstance(done.item, ReasoningItem)
        assert done.item.content is not None
        assert done.item.content[0].text == "I'll search. Then call Jira."
        deltas = [
            event.delta
            for event in events
            if isinstance(event, ResponseReasoningTextDeltaEvent)
        ]
        assert deltas == ["I'll ", "search.", " Then call Jira."]
        completed = events[-1]
        assert isinstance(completed, ResponseCompletedEvent)
        assert [item.type for item in completed.response.output] == ["reasoning"]
        reasoning = completed.response.output[0]
        assert isinstance(reasoning, ReasoningItem)
        assert reasoning.content is not None
        assert reasoning.content[0].text == "I'll search. Then call Jira."

    async def test_mcp_call(self) -> None:
        """PartStart argument text is the first delta; later fragments concatenate."""
        start = ToolCallPart(
            tool_name="mcp__jira__create_issue",
            args='{"title":',
            tool_call_id="call_jira_1",
        )
        end = ToolCallPart(
            tool_name="mcp__jira__create_issue",
            args={"title": "login fails"},
            tool_call_id="call_jira_1",
        )
        _, events = await _project(
            [
                PartStartEvent(index=0, part=start),
                PartDeltaEvent(
                    index=0,
                    delta=ToolCallPartDelta(
                        args_delta=' "login fails"}',
                        tool_call_id="call_jira_1",
                    ),
                ),
                PartEndEvent(index=0, part=end),
                FunctionToolCallEvent(end),
                FunctionToolResultEvent(
                    ToolReturnPart(
                        tool_name="mcp__jira__create_issue",
                        content='{"key":"PROJ-1"}',
                        tool_call_id="call_jira_1",
                    )
                ),
                _run_result("Created PROJ-1"),
            ]
        )
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.output_item.added",
                "response.mcp_call.in_progress",
                "response.mcp_call_arguments.delta",
                "response.mcp_call_arguments.delta",
                "response.mcp_call_arguments.done",
                "response.mcp_call.completed",
                "response.output_item.done",
                "response.completed",
            ],
        )
        added = events[2]
        assert isinstance(added, ResponseOutputItemAddedEvent)
        assert isinstance(added.item, McpCall)
        assert added.item.arguments == ""
        assert added.item.server_label == "jira"
        assert added.item.name == "create_issue"
        deltas = [
            event.delta
            for event in events
            if isinstance(event, ResponseMcpCallArgumentsDeltaEvent)
        ]
        assert deltas == ['{"title":', ' "login fails"}']
        done = events[8]
        assert isinstance(done, ResponseOutputItemDoneEvent)
        assert isinstance(done.item, McpCall)
        assert done.item.arguments == '{"title": "login fails"}'
        assert "".join(deltas) == done.item.arguments
        assert done.item.output == '{"key":"PROJ-1"}'

    async def test_mcp_call_dict_deltas(self) -> None:
        """Dict-shaped args are buffered; one JSON delta is emitted at part end."""
        start = ToolCallPart(
            tool_name="mcp__jira__create_issue",
            args={"title": "login fails", "priority": "low"},
            tool_call_id="call_jira_1",
        )
        end = ToolCallPart(
            tool_name="mcp__jira__create_issue",
            args={"title": "login fails", "priority": "high"},
            tool_call_id="call_jira_1",
        )
        _, events = await _project(
            [
                PartStartEvent(index=0, part=start),
                PartDeltaEvent(
                    index=0,
                    delta=ToolCallPartDelta(
                        args_delta={"priority": "high"},
                        tool_call_id="call_jira_1",
                    ),
                ),
                PartEndEvent(index=0, part=end),
                FunctionToolCallEvent(end),
                FunctionToolResultEvent(
                    ToolReturnPart(
                        tool_name="mcp__jira__create_issue",
                        content='{"key":"PROJ-1"}',
                        tool_call_id="call_jira_1",
                    )
                ),
                _run_result("Created PROJ-1"),
            ]
        )
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.output_item.added",
                "response.mcp_call.in_progress",
                "response.mcp_call_arguments.delta",
                "response.mcp_call_arguments.done",
                "response.mcp_call.completed",
                "response.output_item.done",
                "response.completed",
            ],
        )
        deltas = [
            event.delta
            for event in events
            if isinstance(event, ResponseMcpCallArgumentsDeltaEvent)
        ]
        added = events[2]
        assert isinstance(added, ResponseOutputItemAddedEvent)
        assert isinstance(added.item, McpCall)
        assert added.item.arguments == ""
        assert deltas == ['{"title": "login fails", "priority": "high"}']
        done = events[7]
        assert isinstance(done, ResponseOutputItemDoneEvent)
        assert isinstance(done.item, McpCall)
        assert done.item.arguments == '{"title": "login fails", "priority": "high"}'
        assert "".join(deltas) == done.item.arguments

    async def test_file_search_call(self) -> None:
        """search_knowledge becomes one file_search_call item."""
        part = ToolCallPart(
            tool_name="search_knowledge",
            args={"query": "what is a pod"},
            tool_call_id="call_rag",
        )
        match = KnowledgeMatch(
            chunk=KnowledgeChunk(
                content="A pod is the smallest deployable unit.",
                id="chunk-1",
                metadata={"title": "Pods"},
            ),
            document=KnowledgeDocument(id="chunk-1"),
            score=0.91,
            id="chunk-1",
        )
        _, events = await _project(
            [
                PartStartEvent(index=0, part=part),
                PartEndEvent(index=0, part=part),
                FunctionToolCallEvent(part),
                FunctionToolResultEvent(
                    ToolReturnPart(
                        tool_name="search_knowledge",
                        content=[match],
                        tool_call_id="call_rag",
                    )
                ),
                _run_result("A pod is ..."),
            ]
        )
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.output_item.added",
                "response.file_search_call.in_progress",
                "response.file_search_call.searching",
                "response.file_search_call.completed",
                "response.output_item.done",
                "response.completed",
            ],
        )
        added = events[2]
        assert isinstance(added, ResponseOutputItemAddedEvent)
        assert isinstance(added.item, FileSearchToolCall)
        assert list(added.item.queries) == ["what is a pod"]
        done = events[6]
        assert isinstance(done, ResponseOutputItemDoneEvent)
        assert isinstance(done.item, FileSearchToolCall)
        assert done.item.status == "completed"
        assert done.item.results is not None
        assert done.item.results[0].text == match.content
        assert done.item.results[0].filename == "Pods"

    async def test_file_search_call_failed(self) -> None:
        """A failed search omits .completed and closes the item as failed."""
        part = ToolCallPart(
            tool_name="search_knowledge",
            args={"query": "what is a pod"},
            tool_call_id="call_rag",
        )
        _, events = await _project(
            [
                PartStartEvent(index=0, part=part),
                PartEndEvent(index=0, part=part),
                FunctionToolCallEvent(part),
                FunctionToolResultEvent(
                    RetryPromptPart(
                        content="search failed",
                        tool_name="search_knowledge",
                        tool_call_id="call_rag",
                    )
                ),
                _run_result("done"),
            ]
        )
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.output_item.added",
                "response.file_search_call.in_progress",
                "response.file_search_call.searching",
                "response.output_item.done",
                "response.completed",
            ],
        )
        done = events[5]
        assert isinstance(done, ResponseOutputItemDoneEvent)
        assert isinstance(done.item, FileSearchToolCall)
        assert done.item.status == "failed"
        assert done.item.results is None

    async def test_skill_call(self) -> None:
        """PartStart skill args are the first function_call arguments delta."""
        start = ToolCallPart(
            tool_name="load_skill",
            args='{"name":',
            tool_call_id="call_skill",
        )
        end = ToolCallPart(
            tool_name="load_skill",
            args={"name": "git"},
            tool_call_id="call_skill",
        )
        _, events = await _project(
            [
                PartStartEvent(index=0, part=start),
                PartDeltaEvent(
                    index=0,
                    delta=ToolCallPartDelta(
                        args_delta=' "git"}',
                        tool_call_id="call_skill",
                    ),
                ),
                PartEndEvent(index=0, part=end),
                FunctionToolCallEvent(end),
                FunctionToolResultEvent(
                    ToolReturnPart(
                        tool_name="load_skill",
                        content="ok",
                        tool_call_id="call_skill",
                    )
                ),
                _run_result("ok"),
            ]
        )
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.output_item.added",
                "response.function_call_arguments.delta",
                "response.function_call_arguments.delta",
                "response.function_call_arguments.done",
                "response.output_item.done",
                "response.completed",
            ],
        )
        added = events[2]
        assert isinstance(added, ResponseOutputItemAddedEvent)
        assert isinstance(added.item, FunctionToolCall)
        assert added.item.arguments == ""
        assert added.item.name == "load_skill"
        deltas = [
            event.delta
            for event in events
            if isinstance(event, ResponseFunctionCallArgumentsDeltaEvent)
        ]
        assert deltas == ['{"name":', ' "git"}']
        done = events[6]
        assert isinstance(done, ResponseOutputItemDoneEvent)
        assert isinstance(done.item, FunctionToolCall)
        assert done.item.arguments == '{"name": "git"}'
        assert "".join(deltas) == done.item.arguments
        assert done.item.status == "completed"

    async def test_deferred_function_call(self) -> None:
        """A deferred client tool streams PartStart args then remaining deltas."""
        start = ToolCallPart(
            tool_name="get_weather",
            args='{"city":',
            tool_call_id="call_weather",
        )
        end = ToolCallPart(
            tool_name="get_weather",
            args={"city": "Boston"},
            tool_call_id="call_weather",
        )
        _, events = await _project(
            [
                PartStartEvent(index=0, part=start),
                PartDeltaEvent(
                    index=0,
                    delta=ToolCallPartDelta(
                        args_delta=' "Boston"}',
                        tool_call_id="call_weather",
                    ),
                ),
                PartEndEvent(index=0, part=end),
                FunctionToolCallEvent(end),
                DeferredToolRequestsEvent(requests=DeferredToolRequests(calls=[end])),
                _run_result(DeferredToolRequests(calls=[end])),
            ]
        )
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.output_item.added",
                "response.function_call_arguments.delta",
                "response.function_call_arguments.delta",
                "response.function_call_arguments.done",
                "response.output_item.done",
                "response.completed",
            ],
        )
        added = events[2]
        assert isinstance(added, ResponseOutputItemAddedEvent)
        assert isinstance(added.item, FunctionToolCall)
        assert added.item.arguments == ""
        assert added.item.name == "get_weather"
        assert added.item.call_id == "call_weather"
        deltas = [
            event.delta
            for event in events
            if isinstance(event, ResponseFunctionCallArgumentsDeltaEvent)
        ]
        assert deltas == ['{"city":', ' "Boston"}']
        done = events[6]
        assert isinstance(done, ResponseOutputItemDoneEvent)
        assert isinstance(done.item, FunctionToolCall)
        assert done.item.arguments == '{"city": "Boston"}'
        assert "".join(deltas) == done.item.arguments

    async def test_parallel_call_late_fragment_before_arguments_done(self) -> None:
        """A fragment for call A after B starts is still a delta; done waits for dispatch."""
        a_start = ToolCallPart(
            tool_name="get_weather",
            args='{"city":',
            tool_call_id="call_a",
        )
        a_mid = ToolCallPart(
            tool_name="get_weather",
            args='{"city":',
            tool_call_id="call_a",
        )
        a_done = ToolCallPart(
            tool_name="get_weather",
            args='{"city": "Boston"}',
            tool_call_id="call_a",
        )
        b = ToolCallPart(
            tool_name="get_weather",
            args='{"city": "NYC"}',
            tool_call_id="call_b",
        )
        _, events = await _project(
            [
                PartStartEvent(index=0, part=a_start),
                PartEndEvent(index=0, part=a_mid, next_part_kind="tool-call"),
                PartStartEvent(index=1, part=b, previous_part_kind="tool-call"),
                PartDeltaEvent(
                    index=0,
                    delta=ToolCallPartDelta(
                        args_delta=' "Boston"}',
                        tool_call_id="call_a",
                    ),
                ),
                PartEndEvent(index=1, part=b),
                FunctionToolCallEvent(a_done),
                FunctionToolCallEvent(b),
                DeferredToolRequestsEvent(
                    requests=DeferredToolRequests(calls=[a_done, b])
                ),
                _run_result(DeferredToolRequests(calls=[a_done, b])),
            ]
        )
        deltas = [
            event
            for event in events
            if isinstance(event, ResponseFunctionCallArgumentsDeltaEvent)
        ]
        dones = [
            event
            for event in events
            if isinstance(event, ResponseFunctionCallArgumentsDoneEvent)
        ]
        assert [event.delta for event in deltas] == [
            '{"city":',
            '{"city": "NYC"}',
            ' "Boston"}',
        ]
        assert [event.item_id for event in dones] == ["call_a", "call_b"]
        assert dones[0].arguments == '{"city": "Boston"}'
        assert dones[1].arguments == '{"city": "NYC"}'
        late_delta = deltas[-1]
        assert late_delta.item_id == "call_a"
        assert late_delta.delta == ' "Boston"}'
        assert all(late_delta.sequence_number < done.sequence_number for done in dones)


class TestServerToolFiltering:
    """Server-deployed tools are omitted when filter_server_tools is on."""

    async def test_omits_file_search_and_indexes_message_at_zero(self) -> None:
        """A hidden search does not occupy output_index 0 for the next message."""
        search = ToolCallPart(
            tool_name="search_knowledge",
            args={"query": "what is a pod"},
            tool_call_id="call_rag",
        )
        text = TextPart(content="A pod is ...")
        _, events = await _project(
            [
                PartStartEvent(index=0, part=search),
                PartEndEvent(index=0, part=search),
                FunctionToolCallEvent(search),
                FunctionToolResultEvent(
                    ToolReturnPart(
                        tool_name="search_knowledge",
                        content=[],
                        tool_call_id="call_rag",
                    )
                ),
                PartStartEvent(index=1, part=text),
                PartEndEvent(index=1, part=text),
                _run_result("A pod is ..."),
            ],
            policy=ProjectionPolicy(
                filter_server_tools=True,
                available_quotas={"user": 100},
            ),
        )
        assert "file_search_call" not in " ".join(_event_types(events))
        added = next(
            event for event in events if isinstance(event, ResponseOutputItemAddedEvent)
        )
        assert added.output_index == 0
        assert isinstance(added.item, ResponseMessage)
        completed = events[-1]
        assert isinstance(completed, ResponseCompletedEvent)
        assert [item.type for item in completed.response.output] == ["message"]

    async def test_omits_configured_mcp(self) -> None:
        """Configured MCP tools produce no output items when filtering is on."""
        part = ToolCallPart(
            tool_name="mcp__jira__create_issue",
            args={"title": "login fails"},
            tool_call_id="call_jira_1",
        )
        _, events = await _project(
            [
                PartStartEvent(index=0, part=part),
                PartEndEvent(index=0, part=part),
                FunctionToolCallEvent(part),
                FunctionToolResultEvent(
                    ToolReturnPart(
                        tool_name="mcp__jira__create_issue",
                        content='{"key":"PROJ-1"}',
                        tool_call_id="call_jira_1",
                    )
                ),
                _run_result("Created PROJ-1"),
            ],
            policy=ProjectionPolicy(
                filter_server_tools=True,
                configured_mcp_labels=frozenset({"jira"}),
                available_quotas={"user": 100},
            ),
        )
        _assert_sequence(
            events,
            [
                "response.created",
                "response.in_progress",
                "response.completed",
            ],
        )
        completed = events[-1]
        assert isinstance(completed, ResponseCompletedEvent)
        assert completed.response.output == []
