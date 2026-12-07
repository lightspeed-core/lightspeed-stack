"""Simple tests for client function tool output status mapping."""

from pydantic_ai.exceptions import ToolFailed

from responses.models.items import FunctionToolCallOutput
from responses.prompt.deferred import deferred_call_result_from_function_output
from responses.prompt.function_output import (
    client_tool_failure_message,
    client_tool_return_outcome,
)


def test_client_tool_return_outcome_maps_statuses() -> None:
    """Failed and incomplete statuses map to failed and interrupted outcomes."""
    assert client_tool_return_outcome(None) == "success"
    assert client_tool_return_outcome("FAILED") == "failed"
    assert client_tool_return_outcome("incomplete") == "interrupted"


def test_client_tool_failure_message_uses_defaults() -> None:
    """Empty output text falls back to standard failed or incomplete messages."""
    assert client_tool_failure_message("", "failed") == "Tool call failed."
    assert client_tool_failure_message("", "interrupted") == "Tool call incomplete."
    assert client_tool_failure_message("denied", "failed") == "denied"


def test_deferred_call_result_from_function_output_direct() -> None:
    """Deferred mapping returns ToolFailed for failed status without custom text."""
    output = FunctionToolCallOutput(call_id="c9", output="", status="failed")
    result = deferred_call_result_from_function_output(output)
    assert isinstance(result, ToolFailed)
    assert str(result) == "Tool call failed."
