"""Project Pydantic AI agent stream events into OpenResponses events."""

# pylint: disable=too-many-lines

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Optional, cast
from uuid import uuid4

from pydantic_ai.exceptions import ContentFilterError
from pydantic_ai.messages import (
    DeferredToolRequestsEvent,
    FunctionToolCallEvent,
    FunctionToolResultEvent,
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
from pydantic_ai.ui import UIEventStream

from agent.execution.projector import AgentEventProjector
from responses.models.config import ResponseError
from responses.models.content import (
    OutputMessageContent,
    OutputTextPart,
    StreamReasoningTextPart,
    StreamTextPart,
)
from responses.models.events import (
    ResponseCompletedEvent,
    ResponseContentPartAddedEvent,
    ResponseContentPartDoneEvent,
    ResponseCreatedEvent,
    ResponseFailedEvent,
    ResponseFileSearchCallCompletedEvent,
    ResponseFileSearchCallInProgressEvent,
    ResponseFileSearchCallSearchingEvent,
    ResponseFunctionCallArgumentsDeltaEvent,
    ResponseFunctionCallArgumentsDoneEvent,
    ResponseIncompleteEvent,
    ResponseInProgressEvent,
    ResponseMcpCallArgumentsDeltaEvent,
    ResponseMcpCallArgumentsDoneEvent,
    ResponseMcpCallCompletedEvent,
    ResponseMcpCallFailedEvent,
    ResponseMcpCallInProgressEvent,
    ResponseOutputItemAddedEvent,
    ResponseOutputItemDoneEvent,
    ResponseOutputTextDeltaEvent,
    ResponseOutputTextDoneEvent,
    ResponseReasoningTextDeltaEvent,
    ResponseReasoningTextDoneEvent,
    ResponseStreamEvent,
)
from responses.models.items import (
    FileSearchToolCall,
    FunctionToolCall,
    McpCall,
    ReasoningContent,
    ReasoningItem,
    ResponseMessage,
    ResponseOutput,
)
from responses.models.response import ResponseObject
from responses.projector.classify import (
    ProjectedToolKind,
    classify_tool,
    mcp_tool_name,
)
from responses.projector.filtering import is_server_managed_output_item
from responses.projector.knowledge import (
    file_search_queries,
    file_search_results_from_matches,
    knowledge_matches_from_return,
)
from responses.projector.payload import (
    return_text,
    streamed_arguments_delta,
    tool_close_status,
    usage_from_run,
)
from responses.projector.policy import ProjectionPolicy
from responses.projector.refusal import (
    refusal_message,
    refusal_stream_events,
)
from responses.projector.run_status import terminal_from_run
from responses.projector.sequence import EventSequence
from responses.projector.tracker import (
    ItemTracker,
    OpenTool,
    open_message_part,
    open_reasoning_part,
)

_ResponseStatus = Literal["in_progress", "completed", "failed", "incomplete"]


# pylint: disable=too-many-public-methods
@dataclass(kw_only=True)
class OpenResponsesEventStream(
    UIEventStream[None, ResponseStreamEvent, Any, Any],
    AgentEventProjector[ResponseStreamEvent],
):
    """Maps agent run events to OpenResponses stream events.

    Feed agent stream output into transform_stream. Streaming mode encodes SSE;
    non-streaming mode drains the same stream into final_response. Shield
    skips surface as native PAI part events (start and end, no token deltas).

    The response field is the live envelope; lifecycle events receive a deep
    copy so later edits do not change already-sent payloads.
    """

    response: ResponseObject
    policy: ProjectionPolicy = field(default_factory=ProjectionPolicy)
    item_tracker: ItemTracker = field(default_factory=ItemTracker)
    _sequence: EventSequence = field(default_factory=EventSequence)

    @property
    def final_response(self) -> ResponseObject:
        """Client-facing response built from the same projected items as SSE."""
        return self._snapshot()

    # --- UIEventStream overrides (begin) ---

    def encode_event(self, event: ResponseStreamEvent) -> str:
        """Encode one OpenResponses event as an SSE chunk."""
        payload = event.model_dump(mode="json", exclude_none=True)
        return f"event: {event.type}\ndata: {json.dumps(payload)}\n\n"

    async def consume(self, stream: AsyncIterator[Any]) -> ResponseObject:
        """Drain the agent stream and return the final response envelope.

        Args:
            stream: Native agent run events from Pydantic AI.

        Returns:
            The same response body as on the terminal completed or failed event.

        """
        async for _ in self.transform_stream(stream):
            pass
        return self._snapshot()

    async def before_stream(self) -> AsyncIterator[ResponseStreamEvent]:
        """Emit response.created and response.in_progress."""
        self.item_tracker.lifecycle_started = True
        self.response.status = "in_progress"
        yield ResponseCreatedEvent(
            response=self._snapshot(), sequence_number=self._sequence.next()
        )
        yield ResponseInProgressEvent(
            response=self._snapshot(), sequence_number=self._sequence.next()
        )

    async def handle_text_start(
        self, part: TextPart, follows_text: bool = False
    ) -> AsyncIterator[ResponseStreamEvent]:
        """Open a message item, then stream PartStart content as a text delta."""
        if not follows_text:
            for event in self._on_text_start():
                yield event
        for event in self._on_text_delta(TextPartDelta(content_delta=part.content)):
            yield event

    async def handle_text_delta(
        self, delta: TextPartDelta
    ) -> AsyncIterator[ResponseStreamEvent]:
        """Emit output text delta events for assistant text."""
        for event in self._on_text_delta(delta):
            yield event

    async def handle_text_end(
        self, part: TextPart, followed_by_text: bool = False
    ) -> AsyncIterator[ResponseStreamEvent]:
        """Close the current message item when the text part is finished."""
        for event in self._on_text_end(part, followed_by_text):
            yield event

    async def handle_thinking_start(
        self, part: ThinkingPart, follows_thinking: bool = False
    ) -> AsyncIterator[ResponseStreamEvent]:
        """Open a reasoning item, then stream PartStart content as a text delta."""
        if not follows_thinking:
            for event in self._on_thinking_start():
                yield event
        for event in self._on_thinking_delta(
            ThinkingPartDelta(content_delta=part.content)
        ):
            yield event

    async def handle_thinking_delta(
        self, delta: ThinkingPartDelta
    ) -> AsyncIterator[ResponseStreamEvent]:
        """Emit reasoning text delta events."""
        for event in self._on_thinking_delta(delta):
            yield event

    async def handle_thinking_end(
        self, part: ThinkingPart, followed_by_thinking: bool = False
    ) -> AsyncIterator[ResponseStreamEvent]:
        """Close the current reasoning item."""
        for event in self._on_thinking_end(part, followed_by_thinking):
            yield event

    async def handle_tool_call_start(
        self, part: ToolCallPart
    ) -> AsyncIterator[ResponseStreamEvent]:
        """Open a function, MCP, or file-search output item."""
        for event in self._on_tool_call_start(part):
            yield event

    async def handle_tool_call_delta(
        self, delta: ToolCallPartDelta
    ) -> AsyncIterator[ResponseStreamEvent]:
        """Project streamed tool-call arguments."""
        for event in self._on_tool_call_delta(delta):
            yield event

    async def handle_tool_call_end(
        self, part: ToolCallPart
    ) -> AsyncIterator[ResponseStreamEvent]:
        """Apply the part's arguments; do not freeze them yet."""
        for event in self._on_tool_call_end(part):
            yield event

    async def handle_function_tool_call(
        self, event: FunctionToolCallEvent
    ) -> AsyncIterator[ResponseStreamEvent]:
        """Freeze arguments at dispatch; mark file search as searching."""
        for stream_event in self._on_function_tool_call(event):
            yield stream_event

    async def handle_function_tool_result(
        self, event: FunctionToolResultEvent
    ) -> AsyncIterator[ResponseStreamEvent]:
        """Complete in-loop MCP, file-search, or generic function items."""
        for stream_event in self._on_function_tool_result(event):
            yield stream_event

    async def handle_deferred_tool_requests(
        self, event: DeferredToolRequestsEvent
    ) -> AsyncIterator[ResponseStreamEvent]:
        """Close deferred client tools as function_call items."""
        for stream_event in self._on_deferred_tool_requests(event):
            yield stream_event

    async def handle_run_result(
        self, event: AgentRunResultEvent
    ) -> AsyncIterator[ResponseStreamEvent]:
        """Emit the terminal response event from the agent run result."""
        status, error = terminal_from_run(event.result)
        self._complete_from_result(event.result, status=status, error=error)
        for stream_event in self._terminal_events(status):
            yield stream_event

    async def on_error(self, error: Exception) -> AsyncIterator[ResponseStreamEvent]:
        """Emit a refusal for native content filters, otherwise response.failed."""
        close_events = self._close_open_tools(cancelled=False)
        if isinstance(error, ContentFilterError):
            extra = self._open_refusal(str(error))
            self._mark_terminal("completed")
            for stream_event in (
                *close_events,
                *extra,
                *self._terminal_events("completed"),
            ):
                yield stream_event
            return
        self._mark_terminal(
            "failed",
            error=ResponseError(code="server_error", message=str(error)),
        )
        for stream_event in close_events:
            yield stream_event
        yield ResponseFailedEvent(
            response=self._snapshot(), sequence_number=self._sequence.next()
        )

    async def on_cancelled(self, cancelled: Any) -> AsyncIterator[ResponseStreamEvent]:
        """Emit response.incomplete when the run is cancelled."""
        close_events = self._close_open_tools(cancelled=True)
        self._mark_terminal("incomplete")
        for stream_event in close_events:
            yield stream_event
        yield ResponseIncompleteEvent(
            response=self._snapshot(), sequence_number=self._sequence.next()
        )

    # --- UIEventStream overrides (end) ---

    def _on_text_start(self) -> list[ResponseStreamEvent]:
        """Register an empty assistant message so start text can stream as deltas."""
        events: list[ResponseStreamEvent] = []
        item_id = f"msg_{uuid4()}"
        message = ResponseMessage(
            type="message",
            role="assistant",
            content=[OutputTextPart(text="")],
            id=item_id,
            status="in_progress",
        )
        output_index = self._append_output(message)
        self.item_tracker.open_message = message
        events.extend(
            [
                ResponseOutputItemAddedEvent(
                    response_id=self.response.id,
                    item=message.model_copy(update={"content": []}),
                    output_index=output_index,
                    sequence_number=self._sequence.next(),
                ),
                ResponseContentPartAddedEvent(
                    content_index=0,
                    response_id=self.response.id,
                    item_id=item_id,
                    output_index=output_index,
                    part=StreamTextPart(text=""),
                    sequence_number=self._sequence.next(),
                ),
            ]
        )
        return events

    def _on_text_delta(self, delta: TextPartDelta) -> list[ResponseStreamEvent]:
        """Append streamed text to the current message."""
        if not delta.content_delta:
            return []
        message = self.item_tracker.open_message
        if message is None or message.id is None:
            return []
        self.item_tracker.extend_open_message(delta.content_delta)
        return [
            ResponseOutputTextDeltaEvent(
                content_index=0,
                delta=delta.content_delta,
                item_id=message.id,
                output_index=self._index(message),
                sequence_number=self._sequence.next(),
            )
        ]

    def _on_text_end(
        self, _part: TextPart, followed_by_text: bool
    ) -> list[ResponseStreamEvent]:
        """Close the current message when no further text part follows."""
        if followed_by_text:
            return []
        message = self.item_tracker.open_message
        if message is None or message.id is None:
            return []
        text_part = open_message_part(message)
        text = text_part.text if text_part is not None else ""
        output_index = self._index(message)
        item_id = message.id
        message.status = "completed"
        self.item_tracker.open_message = None
        return [
            ResponseOutputTextDoneEvent(
                content_index=0,
                text=text,
                item_id=item_id,
                output_index=output_index,
                sequence_number=self._sequence.next(),
            ),
            ResponseContentPartDoneEvent(
                content_index=0,
                response_id=self.response.id,
                item_id=item_id,
                output_index=output_index,
                part=StreamTextPart(text=text),
                sequence_number=self._sequence.next(),
            ),
            ResponseOutputItemDoneEvent(
                response_id=self.response.id,
                item=message,
                output_index=output_index,
                sequence_number=self._sequence.next(),
            ),
        ]

    def _on_thinking_start(self) -> list[ResponseStreamEvent]:
        """Register an empty reasoning item so start text can stream as deltas."""
        events: list[ResponseStreamEvent] = []
        item_id = f"rs_{uuid4()}"
        item = ReasoningItem(
            type="reasoning",
            id=item_id,
            content=[ReasoningContent(text="")],
            status="in_progress",
        )
        output_index = self._append_output(item)
        self.item_tracker.open_reasoning = item
        events.extend(
            [
                ResponseOutputItemAddedEvent(
                    response_id=self.response.id,
                    item=item.model_copy(update={"content": []}),
                    output_index=output_index,
                    sequence_number=self._sequence.next(),
                ),
                ResponseContentPartAddedEvent(
                    content_index=0,
                    response_id=self.response.id,
                    item_id=item_id,
                    output_index=output_index,
                    part=StreamReasoningTextPart(text=""),
                    sequence_number=self._sequence.next(),
                ),
            ]
        )
        return events

    def _on_thinking_delta(self, delta: ThinkingPartDelta) -> list[ResponseStreamEvent]:
        """Append thinking text to the current reasoning item."""
        if not delta.content_delta:
            return []
        item = self.item_tracker.open_reasoning
        if item is None:
            return []
        self.item_tracker.extend_open_reasoning(delta.content_delta)
        return [
            ResponseReasoningTextDeltaEvent(
                content_index=0,
                delta=delta.content_delta,
                item_id=item.id,
                output_index=self._index(item),
                sequence_number=self._sequence.next(),
            )
        ]

    def _on_thinking_end(
        self, _part: ThinkingPart, followed_by_thinking: bool
    ) -> list[ResponseStreamEvent]:
        """Close the current reasoning item when thinking is finished."""
        if followed_by_thinking:
            return []
        item = self.item_tracker.open_reasoning
        if item is None:
            return []
        text_part = open_reasoning_part(item)
        text = text_part.text if text_part is not None else ""
        item.status = "completed"
        output_index = self._index(item)
        self.item_tracker.open_reasoning = None
        return [
            ResponseReasoningTextDoneEvent(
                content_index=0,
                text=text,
                item_id=item.id,
                output_index=output_index,
                sequence_number=self._sequence.next(),
            ),
            ResponseContentPartDoneEvent(
                content_index=0,
                response_id=self.response.id,
                item_id=item.id,
                output_index=output_index,
                part=StreamReasoningTextPart(text=text),
                sequence_number=self._sequence.next(),
            ),
            ResponseOutputItemDoneEvent(
                response_id=self.response.id,
                item=item,
                output_index=output_index,
                sequence_number=self._sequence.next(),
            ),
        ]

    def _on_tool_call_start(self, part: ToolCallPart) -> list[ResponseStreamEvent]:
        """Open a typed or generic tool-call output item."""
        kind, server_label = classify_tool(part.tool_name)
        item = self._build_tool_item(kind, part, "", server_label)
        if self._omit_server_tool(item):
            return []
        events: list[ResponseStreamEvent] = []
        output_index = self._append_output(item)
        self.item_tracker.open_tools[part.tool_call_id] = item
        self.item_tracker.last_tool_call_id = part.tool_call_id
        events.append(
            ResponseOutputItemAddedEvent(
                response_id=self.response.id,
                item=item.model_copy(),
                output_index=output_index,
                sequence_number=self._sequence.next(),
            )
        )
        events.extend(self._tool_start_progress(item, output_index))
        if isinstance(item, (FunctionToolCall, McpCall)):
            previous = item.arguments
            updated = self.item_tracker.extend_open_tool_args(
                part.tool_call_id, part.args
            )
            if updated is None or isinstance(updated, FileSearchToolCall):
                return events
            if isinstance(part.args, dict):
                self.item_tracker.buffered_dict_args.add(part.tool_call_id)
            elif isinstance(part.args, str):
                events.extend(
                    self._argument_stream_events(
                        updated,
                        previous=previous,
                        current=updated.arguments,
                        output_index=output_index,
                    )
                )
        return events

    def _on_tool_call_delta(
        self, delta: ToolCallPartDelta
    ) -> list[ResponseStreamEvent]:
        """Append argument deltas onto the matching open tool item."""
        tool_call_id = delta.tool_call_id or self.item_tracker.last_tool_call_id
        if tool_call_id is None:
            return []
        item = self.item_tracker.get_open_tool(tool_call_id)
        if item is None or isinstance(item, FileSearchToolCall):
            return []
        previous = item.arguments
        updated = self.item_tracker.extend_open_tool_args(
            tool_call_id, delta.args_delta
        )
        if updated is None or isinstance(updated, FileSearchToolCall):
            return []
        if delta.args_delta is None:
            return []
        if isinstance(delta.args_delta, dict):
            self.item_tracker.buffered_dict_args.add(tool_call_id)
            return []
        return self._argument_stream_events(
            updated,
            previous=previous,
            current=updated.arguments,
            output_index=self._index(updated),
        )

    def _on_tool_call_end(self, part: ToolCallPart) -> list[ResponseStreamEvent]:
        """Apply accumulated arguments. PartEnd is not arguments.done for parallel calls."""
        item = self.item_tracker.extend_open_tool_args(
            part.tool_call_id,
            part.args,
            replace=True,
        )
        if item is None or isinstance(item, FileSearchToolCall):
            return []
        if part.tool_call_id not in self.item_tracker.buffered_dict_args:
            return []
        self.item_tracker.buffered_dict_args.discard(part.tool_call_id)
        return self._argument_stream_events(
            item,
            previous="",
            current=item.arguments,
            output_index=self._index(item),
        )

    def _on_function_tool_call(
        self, event: FunctionToolCallEvent
    ) -> list[ResponseStreamEvent]:
        """Freeze function/MCP arguments, or emit file-search searching."""
        item = self.item_tracker.get_open_tool(event.part.tool_call_id)
        if item is None:
            return []
        if isinstance(item, FileSearchToolCall):
            self.item_tracker.extend_open_tool_args(
                event.part.tool_call_id,
                event.part.args,
                replace=True,
            )
            return [
                ResponseFileSearchCallSearchingEvent(
                    item_id=item.id,
                    output_index=self._index(item),
                    sequence_number=self._sequence.next(),
                )
            ]
        return self._freeze_tool_arguments(item)

    def _freeze_tool_arguments(
        self, item: FunctionToolCall | McpCall
    ) -> list[ResponseStreamEvent]:
        """Normalize empty arguments and emit arguments.done."""
        item.arguments = item.arguments or "{}"
        return [self._arguments_done(item, self._index(item))]

    def _on_function_tool_result(
        self, event: FunctionToolResultEvent
    ) -> list[ResponseStreamEvent]:
        """Complete an in-loop tool item from its return or retry prompt."""
        part = event.part
        item = self.item_tracker.get_open_tool(part.tool_call_id)
        if item is None:
            return []
        status = tool_close_status(part)
        if isinstance(item, McpCall):
            return self._complete_mcp(part.tool_call_id, item, part, status)
        if isinstance(item, FileSearchToolCall):
            return self._complete_file_search(part.tool_call_id, item, part, status)
        return self._complete_function(part.tool_call_id, item, status)

    def _on_deferred_tool_requests(
        self, event: DeferredToolRequestsEvent
    ) -> list[ResponseStreamEvent]:
        """Mark deferred client function calls completed for the client."""
        events: list[ResponseStreamEvent] = []
        for call in event.requests.calls:
            item = self.item_tracker.get_open_tool(call.tool_call_id)
            if item is None or not isinstance(item, FunctionToolCall):
                continue
            events.extend(self._complete_function(call.tool_call_id, item, "completed"))
        return events

    def _complete_function(
        self, tool_call_id: str, item: FunctionToolCall, status: str
    ) -> list[ResponseStreamEvent]:
        """Finish a generic function_call output item."""
        self.item_tracker.close_tool(tool_call_id)
        item.status = status
        return [
            ResponseOutputItemDoneEvent(
                response_id=self.response.id,
                item=item,
                output_index=self._index(item),
                sequence_number=self._sequence.next(),
            )
        ]

    def _complete_mcp(
        self,
        tool_call_id: str,
        item: McpCall,
        part: ToolReturnPart | RetryPromptPart,
        status: str,
    ) -> list[ResponseStreamEvent]:
        """Finish an mcp_call item with output or error text."""
        self.item_tracker.close_tool(tool_call_id)
        succeeded = status == "completed"
        failed = status == "failed"
        item.output = return_text(part) if succeeded else None
        item.error = return_text(part) if failed else None
        output_index = self._index(item)
        events: list[ResponseStreamEvent] = []
        if failed:
            events.append(
                ResponseMcpCallFailedEvent(
                    item_id=item.id,
                    output_index=output_index,
                    sequence_number=self._sequence.next(),
                )
            )
        elif succeeded:
            events.append(
                ResponseMcpCallCompletedEvent(
                    item_id=item.id,
                    output_index=output_index,
                    sequence_number=self._sequence.next(),
                )
            )
        events.append(
            ResponseOutputItemDoneEvent(
                response_id=self.response.id,
                item=item,
                output_index=output_index,
                sequence_number=self._sequence.next(),
            )
        )
        return events

    def _complete_file_search(
        self,
        tool_call_id: str,
        item: FileSearchToolCall,
        part: ToolReturnPart | RetryPromptPart,
        status: str,
    ) -> list[ResponseStreamEvent]:
        """Finish a file_search_call item and attach knowledge results when present."""
        self.item_tracker.close_tool(tool_call_id)
        succeeded = status == "completed"
        results = None
        if (
            succeeded
            and self.policy.include_file_search_results
            and isinstance(part, ToolReturnPart)
        ):
            results = file_search_results_from_matches(
                knowledge_matches_from_return(part.content)
            )
        item.status = status
        item.results = results
        output_index = self._index(item)
        events: list[ResponseStreamEvent] = []
        if succeeded:
            events.append(
                ResponseFileSearchCallCompletedEvent(
                    item_id=item.id,
                    output_index=output_index,
                    sequence_number=self._sequence.next(),
                )
            )
        events.append(
            ResponseOutputItemDoneEvent(
                response_id=self.response.id,
                item=item,
                output_index=output_index,
                sequence_number=self._sequence.next(),
            )
        )
        return events

    def _build_tool_item(
        self,
        kind: ProjectedToolKind,
        part: ToolCallPart,
        arguments: str,
        server_label: Optional[str],
    ) -> OpenTool:
        """Create the OpenResponses item for a tool-call part."""
        match kind:
            case ProjectedToolKind.MCP:
                return McpCall(
                    type="mcp_call",
                    id=part.tool_call_id,
                    arguments=arguments,
                    name=mcp_tool_name(part.tool_name),
                    server_label=server_label or "",
                )
            case ProjectedToolKind.FILE_SEARCH:
                return FileSearchToolCall(
                    type="file_search_call",
                    id=part.tool_call_id,
                    queries=file_search_queries(part.args_as_dict()),
                    status="in_progress",
                )
            case ProjectedToolKind.FUNCTION:
                return FunctionToolCall(
                    type="function_call",
                    call_id=part.tool_call_id,
                    name=part.tool_name,
                    arguments=arguments,
                    id=part.tool_call_id,
                    status="in_progress",
                )

    def _tool_start_progress(
        self, item: OpenTool, output_index: int
    ) -> list[ResponseStreamEvent]:
        """Emit in-progress events after output_item.added for a tool."""
        item_id = _tool_id(item)
        if isinstance(item, McpCall):
            return [
                ResponseMcpCallInProgressEvent(
                    item_id=item_id,
                    output_index=output_index,
                    sequence_number=self._sequence.next(),
                )
            ]
        if isinstance(item, FileSearchToolCall):
            return [
                ResponseFileSearchCallInProgressEvent(
                    item_id=item_id,
                    output_index=output_index,
                    sequence_number=self._sequence.next(),
                )
            ]
        return []

    def _argument_stream_events(
        self,
        item: FunctionToolCall | McpCall,
        *,
        previous: str,
        current: str,
        output_index: int,
    ) -> list[ResponseStreamEvent]:
        """Emit a concatenable arguments delta when the JSON grew."""
        chunk = streamed_arguments_delta(previous, current)
        if not chunk:
            return []
        return [self._arguments_delta(item, chunk, output_index)]

    def _arguments_delta(
        self, item: FunctionToolCall | McpCall, delta: str, output_index: int
    ) -> ResponseStreamEvent:
        """Build an arguments-delta event for function or MCP calls."""
        item_id = _tool_id(item)
        if isinstance(item, McpCall):
            return ResponseMcpCallArgumentsDeltaEvent(
                delta=delta,
                item_id=item_id,
                output_index=output_index,
                sequence_number=self._sequence.next(),
            )
        return ResponseFunctionCallArgumentsDeltaEvent(
            delta=delta,
            item_id=item_id,
            output_index=output_index,
            sequence_number=self._sequence.next(),
        )

    def _arguments_done(
        self, item: FunctionToolCall | McpCall, output_index: int
    ) -> ResponseStreamEvent:
        """Build an arguments-done event for function or MCP calls."""
        item_id = _tool_id(item)
        if isinstance(item, McpCall):
            return ResponseMcpCallArgumentsDoneEvent(
                arguments=item.arguments,
                item_id=item_id,
                output_index=output_index,
                sequence_number=self._sequence.next(),
            )
        return ResponseFunctionCallArgumentsDoneEvent(
            arguments=item.arguments,
            item_id=item_id,
            output_index=output_index,
            sequence_number=self._sequence.next(),
        )

    def _omit_server_tool(self, item: OpenTool) -> bool:
        """Return whether a server-deployed tool should be skipped entirely."""
        return self.policy.filter_server_tools and is_server_managed_output_item(
            item, self.policy.configured_mcp_labels, self.policy.client_tool_types
        )

    def _append_output(self, item: ResponseOutput) -> int:
        """Append an item to the live envelope and return its output index."""
        output_index = len(self.response.output)
        self.response.output.append(item)
        return output_index

    def _index(self, item: ResponseOutput) -> int:
        """Return the live output index of an item already in the envelope."""
        for index, output_item in enumerate(self.response.output):
            if output_item is item:
                return index
        raise ValueError("output item is not on the live response envelope")

    def _close_open_tools(self, *, cancelled: bool) -> list[ResponseStreamEvent]:
        """Finish tools still open when the run errors or is cancelled.

        The base adapter only synthesizes results for dispatched calls. Items
        opened at tool-call start and never dispatched stay in open_tools.

        Args:
            cancelled: When True, mark items incomplete. When False, mark them
                failed to match dispatched-call cleanup.

        Returns:
            output_item.done events, plus mcp_call.failed when an MCP call
            errors before it is dispatched.

        """
        status = "incomplete" if cancelled else "failed"
        events: list[ResponseStreamEvent] = []
        for tool_call_id, item in list(self.item_tracker.open_tools.items()):
            self.item_tracker.close_tool(tool_call_id)
            output_index = self._index(item)
            if isinstance(item, (FunctionToolCall, McpCall)):
                events.extend(self._freeze_tool_arguments(item))
            if isinstance(item, (FunctionToolCall, FileSearchToolCall)):
                item.status = status
            if isinstance(item, McpCall) and not cancelled:
                events.append(
                    ResponseMcpCallFailedEvent(
                        item_id=item.id,
                        output_index=output_index,
                        sequence_number=self._sequence.next(),
                    )
                )
            events.append(
                ResponseOutputItemDoneEvent(
                    response_id=self.response.id,
                    item=item,
                    output_index=output_index,
                    sequence_number=self._sequence.next(),
                )
            )
        return events

    def _open_refusal(self, text: str) -> list[ResponseStreamEvent]:
        """Register a completed refusal message and return its stream events."""
        item_id = f"msg_{uuid4()}"
        item = refusal_message(item_id, text, "completed")
        output_index = self._append_output(item)
        return refusal_stream_events(
            response_id=self.response.id,
            item=item,
            output_index=output_index,
            text=text,
            sequence=self._sequence,
        )

    def _terminal_events(self, status: _ResponseStatus) -> list[ResponseStreamEvent]:
        """Build the lifecycle event that closes the response."""
        snapshot = self._snapshot()
        if status == "failed":
            return [
                ResponseFailedEvent(
                    response=snapshot, sequence_number=self._sequence.next()
                )
            ]
        if status == "incomplete":
            return [
                ResponseIncompleteEvent(
                    response=snapshot, sequence_number=self._sequence.next()
                )
            ]
        return [
            ResponseCompletedEvent(
                response=snapshot, sequence_number=self._sequence.next()
            )
        ]

    def _complete_from_result(
        self,
        result: AgentRunResult[Any],
        *,
        status: _ResponseStatus = "completed",
        error: Optional[ResponseError] = None,
    ) -> None:
        """Apply run usage and mark the response terminal."""
        self.response.usage = usage_from_run(result.usage)
        self._mark_terminal(status, error=error)

    def _output_text(self) -> str:
        """Build the response.output_text string from assistant messages."""
        chunks: list[str] = []
        for item in self.response.output:
            if not isinstance(item, ResponseMessage):
                continue
            for part in cast(Sequence[OutputMessageContent], item.content):
                if isinstance(part, OutputTextPart):
                    chunks.append(part.text)
                else:
                    chunks.append(part.refusal)
        return "".join(chunks)

    def _mark_terminal(
        self,
        status: _ResponseStatus,
        error: Optional[ResponseError] = None,
    ) -> None:
        """Write terminal fields onto the live envelope before snapshot."""
        self.response.status = status
        self.response.completed_at = int(time.time())
        if error is not None:
            self.response.error = error
        self.response.available_quotas = dict(self.policy.available_quotas)
        self.response.output_text = self._output_text()

    def _snapshot(self) -> ResponseObject:
        """Return a deep copy of the live envelope for lifecycle events."""
        return self.response.model_copy(deep=True)


def _tool_id(item: OpenTool) -> str:
    """Return the OpenResponses item id for an in-flight tool."""
    return item.call_id if isinstance(item, FunctionToolCall) else item.id
