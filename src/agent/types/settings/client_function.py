"""Client function tool settings for an agent."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from models.api.requests.responses import ResponsesRequest
from responses.models import InputToolFunction


@dataclass
class ClientFunctionToolSettings:
    """One OpenResponses function the client will run.

    Attributes:
        name: Tool name sent to the model.
        description: Human-readable tool description, when present.
        parameters: JSON Schema for arguments, when present.
        strict: Whether the provider should enforce the schema strictly.

    """

    name: str
    description: Optional[str] = None
    parameters: Optional[dict[str, Any]] = None
    strict: Optional[bool] = None

    @classmethod
    def from_responses_request(
        cls, request: ResponsesRequest
    ) -> list[ClientFunctionToolSettings]:
        """Collect client function tools from a Responses request.

        Query requests have no client function tools. Omitted or empty tools
        produce an empty list. Duplicate names keep the first definition.

        Parameters:
            request: Incoming Responses request.

        Returns:
            One setting per uniquely named function tool, in request order.

        """
        tools = request.tools or []
        seen: set[str] = set()
        settings: list[ClientFunctionToolSettings] = []
        for tool in tools:
            if not isinstance(tool, InputToolFunction):
                continue
            if not tool.name or tool.name in seen:
                continue
            seen.add(tool.name)
            settings.append(
                cls(
                    name=tool.name,
                    description=tool.description,
                    parameters=tool.parameters,
                    strict=tool.strict,
                )
            )
        return settings
