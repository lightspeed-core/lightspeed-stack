"""OpenAPI-aligned error response models: HTTP 422 Unprocessable Entity."""

from typing import ClassVar

from fastapi import status
from typing_extensions import Self  # noqa: UP035

from models.api.responses.constants import UNPROCESSABLE_CONTENT_DESCRIPTION
from models.api.responses.error.bases import AbstractErrorResponse


class UnprocessableEntityResponse(AbstractErrorResponse):
    """422 Unprocessable Entity - Request validation failed."""

    description: ClassVar[str] = UNPROCESSABLE_CONTENT_DESCRIPTION
    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "label": "invalid format",
                    "detail": {
                        "response": "Invalid request format",
                        "cause": "Invalid request format. The request body could not be parsed.",
                    },
                },
                {
                    "label": "missing attributes",
                    "detail": {
                        "response": "Missing required attributes",
                        "cause": "Missing required attributes: ['query', 'model', 'provider']",
                    },
                },
                {
                    "label": "invalid value",
                    "detail": {
                        "response": "Invalid attribute value",
                        "cause": "Invalid attachment type: must be one of ['text/plain', "
                        "'application/json', 'application/yaml', 'application/xml']",
                    },
                },
                {
                    "label": "saved prompt invalid",
                    "detail": {
                        "response": "Invalid attribute value",
                        "cause": "Saved prompt name must not be empty",
                    },
                },
                {
                    "label": "saved prompt limit",
                    "detail": {
                        "response": "Saved prompt limit exceeded",
                        "cause": (
                            "Saved prompt limit exceeded: 50 existing prompts, "
                            "maximum is 50"
                        ),
                    },
                },
                {
                    "label": "server mode unavailable",
                    "detail": {
                        "response": "Server mode is not available",
                        "cause": (
                            "This instance has agent step persistence disabled, "
                            "so it cannot keep chat history. Use mode 'client' "
                            "and send the full message history with each request."
                        ),
                    },
                },
                {
                    "label": "unknown tool call",
                    "detail": {
                        "response": "Unknown tool call",
                        "cause": (
                            "Tool results reference unknown tool calls: call_123. "
                            "A tool result must answer a tool call that has no "
                            "result yet."
                        ),
                    },
                },
            ]
        }
    }

    def __init__(self, *, response: str, cause: str) -> None:
        """Create a 422 Unprocessable Entity error response.

        Args:
            response: Human-readable message describing what was unprocessable.
            cause: Specific cause or diagnostic information explaining the error.

        """
        super().__init__(
            response=response,
            cause=cause,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    @classmethod
    def server_mode_unavailable(cls) -> Self:
        """Create a response for AG-UI server mode without agent step persistence.

        Returns:
            A response telling the client to use client mode instead.

        """
        return cls(
            response="Server mode is not available",
            cause=(
                "This instance has agent step persistence disabled, so it cannot "
                "keep chat history. Use mode 'client' and send the full message "
                "history with each request."
            ),
        )

    @classmethod
    def unknown_tool_call(cls, tool_call_ids: list[str]) -> Self:
        """Create a response for AG-UI tool results with no matching tool call.

        Parameters:
            tool_call_ids: Ids of the tool results that matched no tool call.

        Returns:
            A response naming the unmatched tool call ids.

        """
        return cls(
            response="Unknown tool call",
            cause=(
                "Tool results reference unknown tool calls: "
                f"{', '.join(tool_call_ids)}. A tool result must answer a tool "
                "call that has no result yet."
            ),
        )
