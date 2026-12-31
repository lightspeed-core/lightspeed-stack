"""OpenAPI-aligned error response models: HTTP 409 Conflict."""

from typing import ClassVar

from fastapi import status
from typing_extensions import Self  # noqa: UP035

from models.api.responses.constants import CONFLICT_DESCRIPTION
from models.api.responses.error.bases import AbstractErrorResponse


class ConflictResponse(AbstractErrorResponse):
    """409 Conflict - Resource already exists."""

    description: ClassVar[str] = CONFLICT_DESCRIPTION
    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "label": "mcp server",
                    "detail": {
                        "response": "Mcp Server already exists",
                        "cause": (
                            "Mcp Server with name 'test-mcp-server' is already registered"
                        ),
                    },
                },
                {
                    "label": "mcp tool conflict",
                    "detail": {
                        "response": "Tool conflict",
                        "cause": (
                            "Client MCP tool with server_label 'my-server' "
                            "conflicts with a server-configured MCP tool. "
                            "Rename the client tool to avoid the conflict."
                        ),
                    },
                },
                {
                    "label": "file search conflict",
                    "detail": {
                        "response": "Tool conflict",
                        "cause": (
                            "Client file_search tool conflicts with a "
                            "server-configured file_search tool. "
                            "Remove the client file_search to use the server's configuration."
                        ),
                    },
                },
                {
                    "label": "saved prompt",
                    "detail": {
                        "response": "Saved Prompt already exists",
                        "cause": (
                            "Saved Prompt with name 'Deploy to staging' "
                            "is already registered"
                        ),
                    },
                },
                {
                    "label": "run id",
                    "detail": {
                        "response": "Run already exists",
                        "cause": (
                            "Run '123e4567-e89b-12d3-a456-426614174000' already "
                            "exists. Use a new run id for each run."
                        ),
                    },
                },
                {
                    "label": "thread",
                    "detail": {
                        "response": "Thread conflict",
                        "cause": (
                            "Thread 123e4567-e89b-12d3-a456-426614174000 cannot "
                            "continue from run resp_abc123: parent run is not the "
                            "latest run in this thread; branch into a new "
                            "thread_id instead"
                        ),
                    },
                },
            ]
        }
    }

    def __init__(self, *, resource: str, resource_id: str) -> None:
        """Create a 409 Conflict response for a duplicate resource.

        Args:
            resource: Type of the resource (e.g. MCP server).
            resource_id: The identifier of the conflicting resource.

        """
        response = f"{resource.title()} already exists"
        cause = f"{resource.title()} with name '{resource_id}' is already registered"
        super().__init__(
            response=response, cause=cause, status_code=status.HTTP_409_CONFLICT
        )

    @classmethod
    def mcp_tool(cls, server_label: str) -> Self:
        """Create a ConflictResponse for a client MCP tool conflicting with a server-configured one.

        Args:
            server_label: The server_label field that conflicts.

        Returns:
            A response with a cause describing the MCP tool conflict.

        """
        return cls._from_cause(
            response="Tool conflict",
            cause=(
                f"Client MCP tool with server_label '{server_label}' "
                f"conflicts with a server-configured MCP tool. "
                f"Rename the client tool to avoid the conflict."
            ),
        )

    @classmethod
    def file_search(cls) -> Self:
        """Create a ConflictResponse for a client file_search tool conflicting with a server one.

        Returns:
            A response with a cause describing the file_search tool conflict.

        """
        return cls._from_cause(
            response="Tool conflict",
            cause=(
                "Client file_search tool conflicts with a "
                "server-configured file_search tool. "
                "Remove the client file_search to use the server's configuration."
            ),
        )

    @classmethod
    def run_id(cls, run_id: str) -> Self:
        """Create a ConflictResponse for a client run id that is already in use.

        Args:
            run_id: The reused run id.

        Returns:
            A response with a cause describing the run id conflict.

        """
        return cls._from_cause(
            response="Run already exists",
            cause=f"Run '{run_id}' already exists. Use a new run id for each run.",
        )

    @classmethod
    def run_thread(cls, cause: str) -> Self:
        """Create a ConflictResponse for a thread that cannot continue a parent run.

        Args:
            cause: Why the thread and parent run are incompatible.

        Returns:
            A response with the given cause.

        """
        return cls._from_cause(response="Thread conflict", cause=cause)

    @classmethod
    def _from_cause(cls, *, response: str, cause: str) -> Self:
        """Create a ConflictResponse with explicit response and cause strings.

        Args:
            response: Short summary of the conflict.
            cause: Detailed explanation of the conflict.

        Returns:
            A new ConflictResponse instance.

        """
        instance = cls.__new__(cls)
        AbstractErrorResponse.__init__(
            instance,
            response=response,
            cause=cause,
            status_code=status.HTTP_409_CONFLICT,
        )
        return instance
