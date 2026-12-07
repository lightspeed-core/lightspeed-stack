"""Unit tests for deferred client function tool construction."""

from pydantic_ai.capabilities import Toolset
from pydantic_ai.toolsets import ExternalToolset

from agent.capabilities.client_function.factory import ClientFunctionToolFactory
from agent.types.settings.client_function import ClientFunctionToolSettings


def test_no_settings_build_nothing() -> None:
    """An empty settings list produces no capability."""
    assert ClientFunctionToolFactory.build_capability([]) is None


def test_function_tools_become_external_tool_definitions() -> None:
    """Each setting becomes an external tool the client will execute."""
    settings = [
        ClientFunctionToolSettings(
            name="lookup",
            description="Look something up",
            parameters={"type": "object", "properties": {"q": {"type": "string"}}},
            strict=True,
        ),
        ClientFunctionToolSettings(name="search"),
    ]

    capability = ClientFunctionToolFactory.build_capability(settings)

    assert isinstance(capability, Toolset)
    assert isinstance(capability.toolset, ExternalToolset)
    assert capability.toolset.id == "client-function"
    first, second = capability.toolset.tool_defs
    assert first.name == "lookup"
    assert first.description == "Look something up"
    assert first.parameters_json_schema == {
        "type": "object",
        "properties": {"q": {"type": "string"}},
    }
    assert first.strict is True
    assert first.kind == "external"
    assert second.name == "search"
    assert second.parameters_json_schema == {"type": "object", "properties": {}}
    assert second.kind == "external"
