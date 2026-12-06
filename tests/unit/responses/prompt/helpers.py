"""Shared builders and assertions for Responses prompt mapping tests."""

from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import (
    ModelRequest,
    ToolReturn,
    ToolReturnPart,
    UserPromptPart,
)

from responses.models.content import OutputTextPart
from responses.models.items import (
    FunctionToolCall,
    FunctionToolCallOutput,
    ResponseMessage,
)
from responses.prompt.types import ResponsesAgentRunInput


def user(content: str = "hello") -> ResponseMessage:
    """Build a user message."""
    return ResponseMessage(role="user", content=content)


def assistant(text: str = "ok") -> ResponseMessage:
    """Build an assistant message with output text."""
    return ResponseMessage(role="assistant", content=[OutputTextPart(text=text)])


def system(text: str = "be helpful") -> ResponseMessage:
    """Build a system message."""
    return ResponseMessage(role="system", content=text)


def developer(text: str = "be brief") -> ResponseMessage:
    """Build a developer message."""
    return ResponseMessage(role="developer", content=text)


def function_call(
    call_id: str = "c1", name: str = "lookup", arguments: str = "{}"
) -> FunctionToolCall:
    """Build a client function call."""
    return FunctionToolCall(call_id=call_id, name=name, arguments=arguments)


def function_output(
    call_id: str = "c1",
    output: str = "done",
    status: str | None = None,
) -> FunctionToolCallOutput:
    """Build a client function output."""
    return FunctionToolCallOutput(call_id=call_id, output=output, status=status)


def tool_returns(run_input: ResponsesAgentRunInput) -> list[ToolReturnPart]:
    """Collect tool return parts from mapped history."""
    return [
        part
        for message in run_input.message_history
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]


def user_texts_in_history(run_input: ResponsesAgentRunInput) -> list[str]:
    """Return string user-turn content from history (not the current prompt)."""
    texts: list[str] = []
    for message in run_input.message_history:
        if not isinstance(message, ModelRequest):
            continue
        for part in message.parts:
            if isinstance(part, UserPromptPart) and isinstance(part.content, str):
                texts.append(part.content)
    return texts


def deferred_payload(run_input: ResponsesAgentRunInput, call_id: str) -> object:
    """Return the deferred result payload for one client tool call id."""
    assert run_input.deferred_tool_results is not None
    result = run_input.deferred_tool_results.calls[call_id]
    if isinstance(result, ToolFailed):
        return str(result)
    assert isinstance(result, ToolReturn)
    return result.return_value
