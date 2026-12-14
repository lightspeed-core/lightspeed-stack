"""Build agent run input from Responses request input."""

from __future__ import annotations

from typing import Optional

from pydantic_ai.tools import DeferredToolCallResult, DeferredToolResults

from responses.models.items import (
    FileSearchToolCall,
    FunctionToolCall,
    FunctionToolCallOutput,
    McpCall,
    ReasoningItem,
    ResponseInput,
    ResponseItem,
    ResponseMessage,
)
from responses.prompt.content import user_prompt_from_message
from responses.prompt.deferred import deferred_call_result_from_function_output
from responses.prompt.messages import messages_from_items
from responses.prompt.types import AgentUserPrompt, ResponsesAgentRunInput


def run_input_from_response_input(
    response_input: ResponseInput,
) -> ResponsesAgentRunInput:
    """Translate Responses input into agent run arguments.

    A string input becomes one user message. The list ends on a user message as
    the current prompt only when that user message is last; otherwise prompt is
    None so the agent does not add a blank user turn. Pending client function
    outputs after the last model turn go to deferred_tool_results rather than
    history tool returns.

    Args:
        response_input: Responses input as a string or item list.

    Returns:
        Prompt, message history, and optional deferred tool results.

    """
    items = _items_from_response_input(response_input)
    prompt_message, history_items, pending_outputs = _partition_response_items(items)
    return ResponsesAgentRunInput(
        prompt=user_prompt_from_message(prompt_message) or None,
        message_history=messages_from_items(history_items),
        deferred_tool_results=_deferred_tool_results(pending_outputs),
    )


def prompt_from_input(response_input: ResponseInput) -> Optional[AgentUserPrompt]:
    """Return only the current user prompt from Responses input.

    Args:
        response_input: Responses input as a string or item list.

    Returns:
        Prompt content for an agent run, or None when there is no user turn.

    """
    return run_input_from_response_input(response_input).prompt


def _items_from_response_input(response_input: ResponseInput) -> list[ResponseItem]:
    """Normalize Responses input to a list of items.

    Args:
        response_input: Responses input as a string or item list.

    Returns:
        Item list with string input represented as one user message.

    """
    if isinstance(response_input, str):
        return [ResponseMessage(role="user", content=response_input)]
    return list(response_input)


def _partition_response_items(
    items: list[ResponseItem],
) -> tuple[Optional[ResponseMessage], list[ResponseItem], list[FunctionToolCallOutput]]:
    """Split input items into prompt, history, and pending function outputs.

    The last item becomes the prompt when it is a user message. Function outputs
    after the last model continuation are deferred. A later function call is a
    new model response, so earlier outputs stay in history. Remaining items
    stay in history order.

    Args:
        items: Structured Responses input items.

    Returns:
        Optional prompt user message, history items, and pending function outputs.

    """
    remaining = items.copy()
    prompt_message: Optional[ResponseMessage] = None
    if remaining:
        tail = remaining.pop()
        if isinstance(tail, ResponseMessage) and tail.role == "user":
            prompt_message = tail
        else:
            remaining.append(tail)

    deferred: list[FunctionToolCallOutput] = []
    count = len(remaining)
    for offset, item in enumerate(reversed(remaining)):
        if _completes_model_turn(item):
            break
        if isinstance(item, FunctionToolCallOutput):
            remaining.pop(count - offset - 1)
            deferred.append(item)
    deferred.reverse()
    return prompt_message, remaining, deferred


def _completes_model_turn(item: ResponseItem) -> bool:
    """Report whether an input item marks that the model already continued.

    Args:
        item: One Responses input item.

    Returns:
        True for assistant messages, client function calls, and in-loop MCP,
        file search, or reasoning.

    """
    if isinstance(item, ResponseMessage) and item.role == "assistant":
        return True
    return isinstance(
        item, (FunctionToolCall, McpCall, FileSearchToolCall, ReasoningItem)
    )


def _deferred_tool_results(
    outputs: list[FunctionToolCallOutput],
) -> Optional[DeferredToolResults]:
    """Build deferred tool results from pending function outputs.

    Args:
        outputs: Pending client function output items.

    Returns:
        Deferred results keyed by call id, or None when there are none.

    """
    calls: dict[str, DeferredToolCallResult] = {}
    for output in outputs:
        calls[output.call_id] = deferred_call_result_from_function_output(output)
    if not calls:
        return None
    return DeferredToolResults(calls=calls)
