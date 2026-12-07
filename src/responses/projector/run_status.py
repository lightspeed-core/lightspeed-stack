"""Map agent run completion to OpenResponses response status."""

from typing import Any, Literal, Optional

from pydantic_ai.run import AgentRunResult
from pydantic_ai.tools import DeferredToolRequests

from responses.models.config import ResponseError

ResponseStatus = Literal["in_progress", "completed", "failed", "incomplete"]


def terminal_from_run(
    result: AgentRunResult[Any],
) -> tuple[ResponseStatus, Optional[ResponseError]]:
    """Derive terminal status and optional error from a finished agent run.

    Empty native content filters raise ContentFilterError before this runs.
    A completed content_filter run already has client-visible output.

    Args:
        result: Finished agent run from Pydantic AI.

    Returns:
        Status for the response envelope, and an error when the model failed.

    """
    if isinstance(result.output, DeferredToolRequests):
        return "completed", None
    try:
        response = result.response
    except ValueError:
        return "completed", None
    details = response.provider_details or {}
    reason = response.finish_reason
    if details.get("finish_reason") == "cancelled" or reason == "length":
        return "incomplete", None
    if reason == "error":
        message = details.get("error")
        return (
            "failed",
            ResponseError(
                code="server_error",
                message=(
                    message
                    if isinstance(message, str) and message
                    else "The model reported an error."
                ),
            ),
        )
    return "completed", None
