"""Factory for client function tools the model may call and the client runs."""

from typing import Any, Final, Optional

from pydantic_ai.capabilities import Toolset
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import ExternalToolset

from agent.types.settings.client_function import ClientFunctionToolSettings

_EMPTY_PARAMETERS: Final[dict[str, Any]] = {"type": "object", "properties": {}}
_TOOLSET_ID: Final[str] = "client-function"


class ClientFunctionToolFactory:  # pylint: disable=too-few-public-methods
    """Factory for building deferred client function tool capabilities."""

    @staticmethod
    def build_capability(
        settings: list[ClientFunctionToolSettings],
    ) -> Optional[Toolset[object]]:
        """Build an external toolset from client function tool settings.

        Each tool is advertised to the model and deferred for the client to
        execute. The agent run pauses with DeferredToolRequests until the
        next request supplies deferred_tool_results.

        Parameters:
            settings: Client function tools from the Responses request.

        Returns:
            A toolset capability, or None when no function tools are listed.

        """
        if not settings:
            return None
        tool_defs = [_tool_definition(setting) for setting in settings]
        return Toolset(toolset=ExternalToolset(tool_defs, id=_TOOLSET_ID))


def _tool_definition(setting: ClientFunctionToolSettings) -> ToolDefinition:
    """Map one client function setting onto a PAI tool definition.

    Parameters:
        setting: Client function tool from the request.

    Returns:
        External tool definition the model can call.

    """
    parameters = setting.parameters or _EMPTY_PARAMETERS
    return ToolDefinition(
        name=setting.name,
        description=setting.description,
        parameters_json_schema=parameters,
        strict=setting.strict,
        kind="external",
    )
