"""Unit tests for client function tool settings."""

from agent.types.settings.client_function import ClientFunctionToolSettings
from models.api.requests.responses import ResponsesRequest
from responses.models import InputToolFileSearch, InputToolFunction, InputToolMCP


def test_from_responses_request_collects_function_tools() -> None:
    """Only uniquely named function tools become settings, in request order."""
    request = ResponsesRequest(
        input="go",
        tools=[
            InputToolFileSearch(vector_store_ids=["vs_1"]),
            InputToolFunction(
                name="lookup",
                description="Look something up",
                parameters={"type": "object", "properties": {"q": {"type": "string"}}},
                strict=True,
            ),
            InputToolMCP(server_label="docs", server_url="https://mcp.example/docs"),
            InputToolFunction(name="lookup", description="duplicate", parameters=None),
            InputToolFunction(name="search", parameters=None),
            InputToolFunction(name="", parameters=None),
        ],
    )

    settings = ClientFunctionToolSettings.from_responses_request(request)

    assert settings == [
        ClientFunctionToolSettings(
            name="lookup",
            description="Look something up",
            parameters={"type": "object", "properties": {"q": {"type": "string"}}},
            strict=True,
        ),
        ClientFunctionToolSettings(name="search"),
    ]


def test_from_responses_request_without_tools_is_empty() -> None:
    """Omitted or empty tools produce no client function settings."""
    assert not ClientFunctionToolSettings.from_responses_request(
        ResponsesRequest(input="go")
    )
    assert not ClientFunctionToolSettings.from_responses_request(
        ResponsesRequest(input="go", tools=[])
    )
