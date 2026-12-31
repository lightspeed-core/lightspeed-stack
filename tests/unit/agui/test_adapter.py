"""Unit tests for the history-aware AG-UI adapter."""

from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
from ag_ui.core import (
    AssistantMessage,
    FunctionCall,
    Message,
    RunAgentInput,
    ToolCall,
    ToolMessage,
    UserMessage,
)
from pydantic_ai import Agent
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel

from agui.adapter import HistoryAwareAGUIAdapter, get_pending_tool_calls
from agui.errors import UnknownToolCallError

CALL_ID = "call_pending"


def _make_adapter(
    messages: Sequence[Message], stored_history: Sequence[ModelMessage] = ()
) -> HistoryAwareAGUIAdapter[None, Any]:
    """Build an adapter over the given AG-UI messages and stored history."""
    run_input = RunAgentInput(
        thread_id="thread",
        run_id="run",
        state=None,
        messages=list(messages),
        tools=[],
        context=[],
        forwarded_props=None,
    )
    return HistoryAwareAGUIAdapter(
        agent=Agent(TestModel()),
        run_input=run_input,
        stored_history=list(stored_history),
    )


def _history_with_pending_call() -> list[ModelMessage]:
    """Build stored history that ends on an unanswered tool call."""
    return [
        ModelRequest(parts=[UserPromptPart(content="What is the weather?")]),
        ModelResponse(
            parts=[
                TextPart(content="Let me check."),
                ToolCallPart(
                    tool_name="get_weather",
                    args={"city": "Brno"},
                    tool_call_id=CALL_ID,
                ),
            ]
        ),
    ]


def _tool_message(tool_call_id: str = CALL_ID, content: str = "sunny") -> ToolMessage:
    """Build an AG-UI tool result message."""
    return ToolMessage(id="tool-msg", tool_call_id=tool_call_id, content=content)


def test_get_pending_tool_calls_skips_answered_calls() -> None:
    """Calls answered by a tool return or retry prompt are not pending."""
    history: list[ModelMessage] = [
        ModelResponse(
            parts=[
                ToolCallPart(tool_name="a", args={}, tool_call_id="call_a"),
                ToolCallPart(tool_name="b", args={}, tool_call_id="call_b"),
                ToolCallPart(tool_name="c", args={}, tool_call_id="call_c"),
            ]
        ),
        ModelRequest(
            parts=[
                ToolReturnPart(tool_name="a", content="ok", tool_call_id="call_a"),
                RetryPromptPart(content="bad", tool_name="b", tool_call_id="call_b"),
            ]
        ),
    ]

    assert list(get_pending_tool_calls(history)) == ["call_c"]


def test_get_pending_tool_calls_empty_history() -> None:
    """Empty history has no pending calls."""
    assert not get_pending_tool_calls([])


def test_tool_result_for_stored_pending_call_is_loaded() -> None:
    """A tool result for a stored pending call loads as a tool return only."""
    adapter = _make_adapter([_tool_message()], _history_with_pending_call())

    messages = adapter.messages

    assert len(messages) == 1
    request = messages[0]
    assert isinstance(request, ModelRequest)
    assert len(request.parts) == 1
    part = request.parts[0]
    assert isinstance(part, ToolReturnPart)
    assert part.tool_call_id == CALL_ID
    assert part.tool_name == "get_weather"
    assert part.content == "sunny"


def test_tool_result_followed_by_user_message() -> None:
    """A user message after the tool result is loaded into the same request."""
    adapter = _make_adapter(
        [_tool_message(), UserMessage(id="user-msg", content="Thanks!")],
        _history_with_pending_call(),
    )

    messages = adapter.messages

    assert len(messages) == 1
    request = messages[0]
    assert isinstance(request, ModelRequest)
    assert isinstance(request.parts[0], ToolReturnPart)
    assert isinstance(request.parts[1], UserPromptPart)
    assert request.parts[1].content == "Thanks!"


def test_leading_assistant_message_in_run_input_is_kept() -> None:
    """Assistant parts sent in the run input survive removing the stored calls."""
    adapter = _make_adapter(
        [
            AssistantMessage(id="assistant-msg", content="Checking now."),
            _tool_message(),
        ],
        _history_with_pending_call(),
    )

    messages = adapter.messages

    assert len(messages) == 2
    response, request = messages
    assert isinstance(response, ModelResponse)
    assert len(response.parts) == 1
    assert isinstance(response.parts[0], TextPart)
    assert response.parts[0].content == "Checking now."
    assert isinstance(request, ModelRequest)
    assert isinstance(request.parts[0], ToolReturnPart)


def test_tool_result_for_unknown_call_raises() -> None:
    """A tool result whose call is not in the request or history is rejected."""
    adapter = _make_adapter(
        [_tool_message(tool_call_id="call_unknown")], _history_with_pending_call()
    )

    with pytest.raises(UnknownToolCallError) as exc_info:
        _ = adapter.messages

    assert exc_info.value.tool_call_ids == ["call_unknown"]


def test_tool_result_for_answered_call_raises() -> None:
    """A second result for a stored call that already has one is rejected."""
    history = [
        *_history_with_pending_call(),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_name="get_weather", content="rainy", tool_call_id=CALL_ID
                )
            ]
        ),
    ]
    adapter = _make_adapter([_tool_message()], history)

    with pytest.raises(UnknownToolCallError) as exc_info:
        _ = adapter.messages

    assert exc_info.value.tool_call_ids == [CALL_ID]


def test_tool_result_without_history_raises() -> None:
    """In client mode an unmatched tool result raises UnknownToolCallError."""
    adapter = _make_adapter([_tool_message()])

    with pytest.raises(UnknownToolCallError):
        _ = adapter.messages


def test_client_mode_full_history_loads_unchanged() -> None:
    """Tool calls sent in the run input are matched without stored history."""
    adapter = _make_adapter(
        [
            UserMessage(id="user-msg", content="What is the weather?"),
            AssistantMessage(
                id="assistant-msg",
                tool_calls=[
                    ToolCall(
                        id=CALL_ID,
                        function=FunctionCall(name="get_weather", arguments="{}"),
                    )
                ],
            ),
            _tool_message(),
        ]
    )

    messages = adapter.messages

    assert [type(message) for message in messages] == [
        ModelRequest,
        ModelResponse,
        ModelRequest,
    ]
    response = messages[1]
    assert isinstance(response, ModelResponse)
    assert isinstance(response.parts[0], ToolCallPart)
    assert response.parts[0].tool_call_id == CALL_ID


def test_messages_without_tool_results_ignore_history() -> None:
    """Without tool results the stored history is not consulted."""
    adapter = _make_adapter(
        [UserMessage(id="user-msg", content="Hello")], _history_with_pending_call()
    )

    messages = adapter.messages

    assert len(messages) == 1
    request = messages[0]
    assert isinstance(request, ModelRequest)
    assert isinstance(request.parts[0], UserPromptPart)


@pytest.mark.asyncio
async def test_run_stream_sends_stored_call_and_new_result_to_model() -> None:
    """The model sees the stored tool call followed by the new tool result."""
    seen: list[list[ModelMessage]] = []

    async def capture(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str]:
        seen.append(list(messages))
        yield "It is sunny."

    history = _history_with_pending_call()
    adapter = _make_adapter([_tool_message()], history)
    adapter.agent = Agent(FunctionModel(stream_function=capture))

    async for _event in adapter.run_stream(message_history=history):
        pass

    assert seen
    sent = seen[0]
    assert isinstance(sent[1], ModelResponse)
    assert isinstance(sent[1].parts[-1], ToolCallPart)
    assert sent[1].parts[-1].tool_call_id == CALL_ID
    tool_returns = [
        part
        for message in sent[2:]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    assert [part.tool_call_id for part in tool_returns] == [CALL_ID]
    assert tool_returns[0].content == "sunny"
