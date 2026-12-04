"""Tests for in-flight OpenResponses item tracking."""

from responses.models.content import OutputTextPart
from responses.models.items import (
    FileSearchToolCall,
    FunctionToolCall,
    ReasoningContent,
    ReasoningItem,
    ResponseMessage,
)
from responses.projector.tracker import (
    ItemTracker,
    open_message_part,
    open_reasoning_part,
)


def _message(text: str = "") -> ResponseMessage:
    return ResponseMessage(
        role="assistant",
        content=[OutputTextPart(text=text)],
        id="msg_1",
        status="in_progress",
    )


def _reasoning(text: str = "") -> ReasoningItem:
    return ReasoningItem(
        id="rs_1",
        content=[ReasoningContent(text=text)],
        status="in_progress",
    )


def _function_call(arguments: str = "{}") -> FunctionToolCall:
    return FunctionToolCall(
        call_id="call_1",
        name="get_weather",
        arguments=arguments,
        id="call_1",
        status="in_progress",
    )


def _file_search() -> FileSearchToolCall:
    return FileSearchToolCall(
        id="call_k",
        queries=[],
        status="in_progress",
    )


class TestOpenParts:
    """Streaming helpers return the last output_text or reasoning part."""

    def test_open_message_part(self) -> None:
        """An in-progress message yields its trailing output_text part."""
        message = _message("Hel")
        part = open_message_part(message)
        assert part is not None
        assert part.text == "Hel"

    def test_open_reasoning_part(self) -> None:
        """An in-progress reasoning item yields its trailing content part."""
        reasoning = _reasoning("step")
        part = open_reasoning_part(reasoning)
        assert part is not None
        assert part.text == "step"


class TestExtendText:
    """Text and thinking deltas append onto the open item."""

    def test_extend_open_message(self) -> None:
        """Message deltas concatenate onto the open output_text part."""
        tracker = ItemTracker(open_message=_message("Hel"))
        tracker.extend_open_message("lo")
        assert tracker.open_message is not None
        part = open_message_part(tracker.open_message)
        assert part is not None
        assert part.text == "Hello"

    def test_extend_open_reasoning(self) -> None:
        """Thinking deltas concatenate onto the open reasoning part."""
        tracker = ItemTracker(open_reasoning=_reasoning("I'll "))
        tracker.extend_open_reasoning("search.")
        assert tracker.open_reasoning is not None
        part = open_reasoning_part(tracker.open_reasoning)
        assert part is not None
        assert part.text == "I'll search."


class TestOpenTools:
    """Tool items are keyed by tool_call_id until the call completes."""

    def test_get_and_close_tool(self) -> None:
        """close_tool drops the item from open_tools."""
        item = _function_call()
        tracker = ItemTracker(open_tools={"call_1": item})
        assert tracker.get_open_tool("call_1") is item
        tracker.close_tool("call_1")
        assert tracker.get_open_tool("call_1") is None

    def test_string_argument_delta(self) -> None:
        """String argument fragments concatenate onto function_call.arguments."""
        tracker = ItemTracker(open_tools={"call_1": _function_call("")})
        updated = tracker.extend_open_tool_args("call_1", '{"city":')
        assert isinstance(updated, FunctionToolCall)
        assert updated.arguments == '{"city":'

    def test_dict_argument_delta_merges(self) -> None:
        """Dict argument deltas shallow-merge into function_call.arguments."""
        tracker = ItemTracker(open_tools={"call_1": _function_call("{}")})
        tracker.extend_open_tool_args("call_1", {"city": "Boston"})
        updated = tracker.extend_open_tool_args("call_1", {"units": "c"})
        assert isinstance(updated, FunctionToolCall)
        assert updated.arguments == '{"city": "Boston", "units": "c"}'

    def test_replace_sets_final_arguments(self) -> None:
        """PartEnd replace overwrites streamed arguments with the finished JSON."""
        tracker = ItemTracker(open_tools={"call_1": _function_call('{"city":')})
        updated = tracker.extend_open_tool_args(
            "call_1", {"city": "Boston"}, replace=True
        )
        assert isinstance(updated, FunctionToolCall)
        assert updated.arguments == '{"city": "Boston"}'

    def test_unknown_call_id_is_ignored(self) -> None:
        """A delta for a tool that is not open is a no-op."""
        tracker = ItemTracker()
        assert tracker.extend_open_tool_args("missing", {"q": "x"}) is None

    def test_file_search_queries_on_replace_only(self) -> None:
        """File search ignores streamed args; replace sets queries from the query field."""
        tracker = ItemTracker(open_tools={"call_k": _file_search()})
        streamed = tracker.extend_open_tool_args("call_k", '{"query":')
        assert isinstance(streamed, FileSearchToolCall)
        assert streamed.queries == []
        replaced = tracker.extend_open_tool_args(
            "call_k", {"query": "pods"}, replace=True
        )
        assert isinstance(replaced, FileSearchToolCall)
        assert replaced.queries == ["pods"]
