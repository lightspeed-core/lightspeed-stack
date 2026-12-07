"""Identify server-managed tool items that the projector may omit."""

from collections.abc import Set as AbstractSet

from responses.models.items import (
    FileSearchToolCall,
    McpApprovalRequest,
    McpCall,
    McpListTools,
    ResponseOutput,
)


def is_server_managed_output_item(
    item: ResponseOutput,
    configured_mcp_labels: AbstractSet[str],
    client_tool_types: AbstractSet[str],
) -> bool:
    """Return whether an output item is from a server-deployed tool.

    Args:
        item: Projected output item.
        configured_mcp_labels: MCP server labels owned by the service config.
        client_tool_types: Tool types the client registered on the request.

    Returns:
        True if the item should be omitted when server-tool filtering is on.

    """
    if isinstance(item, (McpCall, McpListTools, McpApprovalRequest)):
        return item.server_label in configured_mcp_labels
    return (
        isinstance(item, FileSearchToolCall) and "file_search" not in client_tool_types
    )
