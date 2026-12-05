"""Tests for Responses projector client/server filtering."""

from responses.models.items import FileSearchToolCall, FunctionToolCall, McpCall
from responses.projector.filtering import is_server_managed_output_item


def _mcp_call(server_label: str = "jira") -> McpCall:
    """Build a minimal MCP output item."""
    return McpCall(
        id="mcp_1",
        arguments="{}",
        name="create_issue",
        server_label=server_label,
    )


class TestIsServerManagedOutputItem:
    """Server-deployed MCP and file search are identified for omitting."""

    def test_configured_mcp_is_server_managed(self) -> None:
        """MCP items whose label is in config are server-managed."""
        assert is_server_managed_output_item(
            _mcp_call("jira"),
            configured_mcp_labels={"jira"},
            client_tool_types=set(),
        )

    def test_client_mcp_is_not_server_managed(self) -> None:
        """MCP items from a client-only label stay visible."""
        assert not is_server_managed_output_item(
            _mcp_call("local"),
            configured_mcp_labels={"jira"},
            client_tool_types={"mcp"},
        )

    def test_function_call_is_never_server_managed(self) -> None:
        """Client function calls are never treated as server tools."""
        item = FunctionToolCall(
            call_id="c1", name="get_weather", arguments="{}", id="c1"
        )
        assert not is_server_managed_output_item(
            item,
            configured_mcp_labels={"jira"},
            client_tool_types=set(),
        )

    def test_file_search_is_server_managed_by_default(self) -> None:
        """File search is server-managed unless the client registered it."""
        item = FileSearchToolCall(id="fs_1", queries=["pods"], status="in_progress")
        assert is_server_managed_output_item(
            item, configured_mcp_labels=set(), client_tool_types=set()
        )

    def test_client_file_search_is_not_server_managed(self) -> None:
        """Client-registered file_search stays visible."""
        item = FileSearchToolCall(id="fs_1", queries=["pods"], status="in_progress")
        assert not is_server_managed_output_item(
            item, configured_mcp_labels=set(), client_tool_types={"file_search"}
        )
