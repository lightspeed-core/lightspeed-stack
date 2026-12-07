"""Map Responses input items to agent message history."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Literal, TypeGuard

from pydantic_ai.messages import (
    INTERRUPTED_TOOL_RETURN_CONTENT,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ModelResponsePart,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from responses.models.content import InputTextPart, OutputTextPart, RefusalPart
from responses.models.items import (
    FileSearchToolCall,
    FunctionToolCall,
    FunctionToolCallOutput,
    McpCall,
    ReasoningItem,
    ResponseItem,
    ResponseMessage,
)
from responses.projector.classify import KNOWLEDGE_TOOL_NAME
from responses.prompt.content import (
    text_from_message_content,
    user_prompt_from_message,
    user_prompt_from_message_content,
)
from responses.prompt.function_output import client_tool_return_outcome
from responses.prompt.knowledge import knowledge_matches_from_file_search_results


def messages_from_items(items: Sequence[ResponseItem]) -> list[ModelMessage]:
    """Convert Responses input items to agent message history in order.

    Unmappable items are skipped. Adjacent client function calls merge into
    one model response.

    Args:
        items: Structured Responses input items.

    Returns:
        Model messages in chronological order.

    """
    tool_names = {
        item.call_id: item.name for item in items if isinstance(item, FunctionToolCall)
    }
    messages: list[ModelMessage] = []
    for item in items:
        for message in _messages_from_item(item, tool_names):
            _append_coalesced_message(messages, message)
    return messages


def _messages_from_item(  # pylint: disable=too-many-return-statements
    item: ResponseItem,
    tool_names: dict[str, str],
) -> list[ModelMessage]:
    """Map one Responses item to zero or more model messages.

    Args:
        item: One Responses input item.
        tool_names: Function call id to tool name for client function outputs.

    Returns:
        Model messages for the item, or an empty list when unmappable.

    """
    match item:
        case ResponseMessage() as message:
            return [_message_to_model_message(message)]
        case FunctionToolCall() as call:
            return [
                ModelResponse(
                    parts=[
                        ToolCallPart(
                            tool_name=call.name,
                            args=call.arguments,
                            tool_call_id=call.call_id,
                        )
                    ]
                )
            ]
        case FunctionToolCallOutput() as output:
            tool_name = tool_names.get(output.call_id)
            if not tool_name:
                return []
            return [
                ModelRequest(
                    parts=[
                        ToolReturnPart(
                            tool_name=tool_name,
                            content=user_prompt_from_message_content(output.output),
                            tool_call_id=output.call_id,
                            outcome=client_tool_return_outcome(output.status),
                        )
                    ]
                )
            ]
        case McpCall() as call:
            return _messages_from_mcp_call(call)
        case FileSearchToolCall() as call:
            return _messages_from_file_search_call(call)
        case ReasoningItem() as reasoning:
            text = _reasoning_text(reasoning)
            if not text:
                return []
            return [ModelResponse(parts=[ThinkingPart(content=text)])]
        case _:
            return []


def _append_coalesced_message(
    messages: list[ModelMessage], incoming: ModelMessage
) -> None:
    """Append a message or merge it with the previous tool call or return.

    Args:
        messages: History built so far; updated in place.
        incoming: Next mapped message.

    """
    if not messages:
        messages.append(incoming)
        return
    last = messages[-1]
    if _all_tool_call_response(last) and _all_tool_call_response(incoming):
        last.parts = [*last.parts, *incoming.parts]
        return
    if _all_tool_return_request(last) and _all_tool_return_request(incoming):
        last.parts = [*last.parts, *incoming.parts]
        return
    messages.append(incoming)


def _all_tool_call_response(message: ModelMessage) -> TypeGuard[ModelResponse]:
    """Report whether a message is a non-empty tool-call model response.

    Args:
        message: Candidate history message.

    Returns:
        True when every part is a tool call on a model response.

    """
    return (
        isinstance(message, ModelResponse)
        and bool(message.parts)
        and all(isinstance(part, ToolCallPart) for part in message.parts)
    )


def _all_tool_return_request(message: ModelMessage) -> TypeGuard[ModelRequest]:
    """Report whether a message is a non-empty tool-return model request.

    Args:
        message: Candidate history message.

    Returns:
        True when every part is a tool return on a model request.

    """
    return (
        isinstance(message, ModelRequest)
        and bool(message.parts)
        and all(isinstance(part, ToolReturnPart) for part in message.parts)
    )


def _message_to_model_message(message: ResponseMessage) -> ModelMessage:
    """Map one Responses chat message to a model request or response.

    Args:
        message: System, developer, user, or assistant message.

    Returns:
        Corresponding model request or response.

    """
    if message.role in ("system", "developer"):
        text = text_from_message_content(message.content)
        return ModelRequest(parts=[SystemPromptPart(content=text)])

    if message.role == "user":
        return ModelRequest(
            parts=[UserPromptPart(content=user_prompt_from_message(message))]
        )

    return ModelResponse(parts=_assistant_response_parts(message))


def _assistant_response_parts(message: ResponseMessage) -> list[ModelResponsePart]:
    """Build assistant text parts from message content.

    Args:
        message: Assistant message from Responses input.

    Returns:
        Text parts for assistant output and refusals.

    """
    content = message.content
    if isinstance(content, str):
        return [TextPart(content=content)] if content else []
    parts: list[ModelResponsePart] = []
    for part in content:
        if isinstance(part, (InputTextPart, OutputTextPart)) and part.text:
            parts.append(TextPart(content=part.text))
        elif isinstance(part, RefusalPart) and part.refusal:
            parts.append(TextPart(content=part.refusal))
    return parts or [TextPart(content="")]


def _messages_from_file_search_call(call: FileSearchToolCall) -> list[ModelMessage]:
    """Map file search to a knowledge tool call and optional return.

    Args:
        call: File search item from Responses input.

    Returns:
        Tool call and a matching tool return.

    """
    arguments: dict[str, object] = {"queries": list(call.queries)}
    if len(call.queries) == 1:
        arguments["query"] = call.queries[0]
    messages: list[ModelMessage] = [
        ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name=KNOWLEDGE_TOOL_NAME,
                    args=json.dumps(arguments),
                    tool_call_id=call.id,
                )
            ]
        )
    ]
    results = [] if call.results is None else call.results
    messages.append(
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_name=KNOWLEDGE_TOOL_NAME,
                    content=knowledge_matches_from_file_search_results(results),
                    tool_call_id=call.id,
                    outcome=_file_search_outcome(call.status),
                )
            ]
        )
    )
    return messages


def _file_search_outcome(
    status: str,
) -> Literal["success", "failed", "interrupted"]:
    """Map file search status to a tool-return outcome.

    Args:
        status: File search status from Responses input.

    Returns:
        Tool return outcome for the agent.

    """
    return client_tool_return_outcome(status)


def _messages_from_mcp_call(call: McpCall) -> list[ModelMessage]:
    """Map an MCP call and optional output or error.

    Args:
        call: MCP tool call from Responses input.

    Returns:
        Tool call and a matching tool return.

    """
    tool_name = f"mcp__{call.server_label}__{call.name}"
    messages: list[ModelMessage] = [
        ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name=tool_name,
                    args=call.arguments,
                    tool_call_id=call.id,
                )
            ]
        )
    ]
    if call.output is not None:
        content: str = call.output
        outcome: Literal["success", "failed", "interrupted"] = "success"
    elif call.error:
        content = call.error
        outcome = "failed"
    else:
        content = INTERRUPTED_TOOL_RETURN_CONTENT
        outcome = "interrupted"
    messages.append(
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_name=tool_name,
                    content=content,
                    tool_call_id=call.id,
                    outcome=outcome,
                )
            ]
        )
    )
    return messages


def _reasoning_text(reasoning: ReasoningItem) -> str:
    """Join reasoning summary and content blocks into one string.

    Args:
        reasoning: Reasoning item from Responses input.

    Returns:
        Combined reasoning text, or an empty string.

    """
    chunks = [block.text for block in reasoning.summary]
    if reasoning.content:
        chunks.extend(block.text for block in reasoning.content)
    return "\n\n".join(chunk for chunk in chunks if chunk)
