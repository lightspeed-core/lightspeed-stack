"""Tests for Responses handler envelope and projector policy."""

from types import SimpleNamespace

from pytest_mock import MockerFixture

from constants import SUBSTITUTED_INSTRUCTIONS_PLACEHOLDER
from models.api.requests.responses import ResponsesRequest
from responses.handler.envelope import (
    _projection_policy,
    _resolved_instructions,
    _resolved_tools,
    build_projector,
)
from responses.models.tools import InputToolFunction, InputToolMCP, OutputToolMCP
from responses.projector import OpenResponsesEventStream
from tests.unit.responses.handler.helpers import make_prepared


class TestResolvedTools:
    """_resolved_tools strips MCP secrets and omits merged server tools."""

    def test_none_when_request_has_no_tools(self) -> None:
        """Omitted tools stay omitted on the envelope."""
        request = ResponsesRequest(input="hi")
        assert (
            _resolved_tools(
                request, filter_server_tools=False, configured_mcp_labels=frozenset()
            )
            is None
        )

    def test_empty_list_when_request_lists_no_tools(self) -> None:
        """An explicit empty tools array is echoed as an empty list."""
        request = ResponsesRequest(input="hi", tools=[])
        assert (
            _resolved_tools(
                request, filter_server_tools=False, configured_mcp_labels=frozenset()
            )
            == []
        )

    def test_function_tools_pass_through(self) -> None:
        """Client function tools are echoed unchanged."""
        tool = InputToolFunction(name="get_weather", parameters=None)
        request = ResponsesRequest(input="hi", tools=[tool])
        resolved = _resolved_tools(
            request, filter_server_tools=True, configured_mcp_labels=frozenset({"jira"})
        )
        assert resolved == [tool]

    def test_mcp_tools_drop_connection_secrets(self) -> None:
        """MCP output items keep the label and allowed tools only."""
        tool = InputToolMCP(
            server_label="local",
            server_url="https://mcp.example",
            authorization="secret",
            allowed_tools=["lookup"],
        )
        request = ResponsesRequest(input="hi", tools=[tool])
        resolved = _resolved_tools(
            request, filter_server_tools=True, configured_mcp_labels=frozenset({"jira"})
        )
        assert resolved == [
            OutputToolMCP(server_label="local", allowed_tools=["lookup"])
        ]

    def test_configured_mcp_omitted_when_filtering(self) -> None:
        """Merged configured MCP servers are not echoed when filtering is on."""
        tool = InputToolMCP(
            server_label="jira",
            server_url="https://jira.example",
        )
        request = ResponsesRequest(input="hi", tools=[tool])
        resolved = _resolved_tools(
            request, filter_server_tools=True, configured_mcp_labels=frozenset({"jira"})
        )
        assert resolved == []

    def test_configured_mcp_kept_when_not_filtering(self) -> None:
        """Configured MCP stays on the envelope when merge filtering is off."""
        tool = InputToolMCP(
            server_label="jira",
            server_url="https://jira.example",
        )
        request = ResponsesRequest(input="hi", tools=[tool])
        resolved = _resolved_tools(
            request,
            filter_server_tools=False,
            configured_mcp_labels=frozenset({"jira"}),
        )
        assert resolved == [OutputToolMCP(server_label="jira", allowed_tools=None)]


class TestResolvedInstructions:
    """_resolved_instructions substitutes omitted client instructions."""

    def test_placeholder_when_client_omitted_instructions(self) -> None:
        """A missing instructions field becomes the substitution placeholder."""
        request = ResponsesRequest(input="hi")
        assert (
            _resolved_instructions(request, "applied")
            == SUBSTITUTED_INSTRUCTIONS_PLACEHOLDER
        )

    def test_applied_instructions_when_client_sent_them(self) -> None:
        """Client-supplied instructions use the resolved system prompt."""
        request = ResponsesRequest(input="hi", instructions="be brief")
        assert _resolved_instructions(request, "applied") == "applied"


def test_projection_policy_include_file_search_results() -> None:
    """file_search_call.results in include enables result rows."""
    prepared = make_prepared(
        include=["file_search_call.results"],
        tools=[InputToolFunction(name="lookup", parameters=None)],
        filter_server_tools=True,
    )
    policy = _projection_policy(prepared, configured_mcp_labels=frozenset({"jira"}))
    assert policy.filter_server_tools is True
    assert policy.configured_mcp_labels == frozenset({"jira"})
    assert policy.client_tool_types == frozenset({"function"})
    assert policy.include_file_search_results is True
    assert (
        _projection_policy(
            make_prepared(tools=[InputToolFunction(name="lookup", parameters=None)]),
            configured_mcp_labels=frozenset(),
        ).include_file_search_results
        is False
    )


def test_build_projector_wires_envelope_and_policy(mocker: MockerFixture) -> None:
    """build_projector exposes safe tools and applied instructions on the envelope."""
    mocker.patch(
        "responses.handler.envelope.configuration",
        SimpleNamespace(mcp_servers=[SimpleNamespace(name="jira")]),
    )
    tool = InputToolMCP(server_label="local", server_url="https://mcp.example")
    prepared = make_prepared(
        tools=[tool],
        filter_server_tools=True,
        instructions="client only",
    )
    prepared.settings.instructions = "from agent settings"
    projector = build_projector(prepared)
    assert isinstance(projector, OpenResponsesEventStream)
    assert projector.policy.configured_mcp_labels == frozenset({"jira"})
    assert projector.response.id == "resp_test"
    assert projector.response.status == "in_progress"
    assert projector.response.tools == [
        OutputToolMCP(server_label="local", allowed_tools=None)
    ]
    assert projector.response.instructions == "from agent settings"
