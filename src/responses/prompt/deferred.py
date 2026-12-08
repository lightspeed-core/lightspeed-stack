"""Map client function tool outputs for deferred agent resume."""

from __future__ import annotations

from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import ToolReturn
from pydantic_ai.tools import DeferredToolCallResult

from responses.models.items import FunctionToolCallOutput
from responses.prompt.content import (
    text_from_message_content,
    user_prompt_from_message_content,
)
from responses.prompt.function_output import (
    client_tool_failure_message,
    client_tool_return_outcome,
)


def deferred_call_result_from_function_output(
    output: FunctionToolCallOutput,
) -> DeferredToolCallResult:
    """Map one client function output to a deferred tool result.

    Success keeps string or multimodal content as a tool return. Failed and
    incomplete statuses become tool-failed errors with a text message.

    Args:
        output: Client function output from Responses input.

    Returns:
        Deferred tool result for the matching call id.

    """
    outcome = client_tool_return_outcome(output.status)
    if outcome != "success":
        return ToolFailed(
            client_tool_failure_message(
                text_from_message_content(output.output), outcome
            )
        )
    return ToolReturn(user_prompt_from_message_content(output.output))
