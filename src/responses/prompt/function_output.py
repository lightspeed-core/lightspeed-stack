"""Map client function tool output status to agent tool outcomes."""

from __future__ import annotations

from typing import Literal, Optional

ClientToolReturnOutcome = Literal["success", "failed", "interrupted"]
_FAILED_DEFAULT_MESSAGE = "Tool call failed."
_INCOMPLETE_DEFAULT_MESSAGE = "Tool call incomplete."


def client_tool_return_outcome(status: Optional[str]) -> ClientToolReturnOutcome:
    """Map a client tool status string to an agent tool-return outcome.

    Args:
        status: Status from Responses input, when present.

    Returns:
        Success, failed, or interrupted outcome for tool return parts.

    """
    normalized = (status or "").lower()
    if normalized == "failed":
        return "failed"
    if normalized == "incomplete":
        return "interrupted"
    return "success"


def client_tool_failure_message(
    output_text: str, outcome: ClientToolReturnOutcome
) -> str:
    """Build the error message for a failed deferred client tool result.

    Args:
        output_text: Text taken from the client tool output body.
        outcome: Mapped client tool outcome.

    Returns:
        Message passed to the agent when resuming a failed tool call.

    """
    if output_text:
        return output_text
    if outcome == "interrupted":
        return _INCOMPLETE_DEFAULT_MESSAGE
    return _FAILED_DEFAULT_MESSAGE
