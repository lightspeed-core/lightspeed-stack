"""MCP server settings for an agent."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import Request
from ogx_api.openai_responses import AllowedToolsFilter

import constants
from configuration import configuration
from log import get_logger
from models.api.requests import QueryRequest, ResponsesRequest
from models.common.responses.types import InputToolMCP
from utils.mcp.mcp_headers import ensure_bearer_prefix

logger = get_logger(__name__)


def _get_mcp_headers_from_request(request: Request) -> dict[str, dict[str, str]]:
    request_mcp_headers: dict[str, dict[str, str]] = {}
    try:
        parsed_headers = json.loads(request.headers.get("MCP-HEADERS", ""))
    except json.JSONDecodeError as error:
        logger.error("MCP headers decode error: %s", error)
    else:
        if isinstance(parsed_headers, dict):
            for server_name, server_headers in parsed_headers.items():
                if isinstance(server_name, str) and isinstance(server_headers, dict):
                    request_mcp_headers[server_name] = {
                        header_name: header_value
                        for header_name, header_value in server_headers.items()
                        if isinstance(header_name, str)
                        and isinstance(header_value, str)
                    }
        else:
            logger.error(
                "MCP headers wrong type supplied (mcp headers must be a "
                "dictionary), but type %s was supplied",
                type(parsed_headers),
            )
    return request_mcp_headers


def _headers_for_client_tool(tool: InputToolMCP) -> dict[str, Any]:
    """Copy a client MCP tool's headers and include its authorization.

    Parameters:
        tool: Client MCP tool from the Responses request.

    Returns:
        The tool headers. When ``authorization`` is set, it is included as
        an ``Authorization`` header. A raw token receives the ``Bearer``
        scheme, and a value that already has that scheme is left unchanged.

    """
    headers = dict(tool.headers or {})
    if not tool.authorization:
        return headers

    for name in [name for name in headers if name.lower() == "authorization"]:
        del headers[name]
    headers["Authorization"] = ensure_bearer_prefix(tool.authorization)
    return headers


def _enabled_from_allowed_tools(
    allowed_tools: list[str] | AllowedToolsFilter | None,
) -> bool | list[str]:
    """Map a client MCP tool's allowed tools onto the settings enabled flag.

    Parameters:
        allowed_tools: Restriction from the client MCP tool. ``None`` leaves
            every tool on the server enabled.

    Returns:
        ``True`` when the server is unrestricted, ``False`` when the
        restriction names no tools, or the allowed tool names.

    """
    if isinstance(allowed_tools, list):
        return allowed_tools or False
    if isinstance(allowed_tools, AllowedToolsFilter):
        if allowed_tools.tool_names is None:
            return True
        return list(allowed_tools.tool_names) or False
    return True


@dataclass
class MCPSettings:
    """Settings for an MCP server."""

    id: str
    url: str
    headers: dict[str, Any] = field(default_factory=dict)
    enabled: bool | list[str] = True

    @classmethod
    def from_query_request(
        cls, request: Request, query_request: QueryRequest, token: str
    ) -> list[MCPSettings]:
        """Build MCP settings for every configured MCP server.

        Parameters:
            request: Incoming HTTP request. Supplies client MCP headers and
                allowlisted headers to propagate.
            query_request: Incoming query. ``no_tools`` disables every server.
            token: Authenticated user token. Used for ``kubernetes``
                authorization headers.

        Returns:
            One MCP setting per configured server, including that server's
            resolved headers. ``enabled`` is false when the query disables
            tools, when a client authorization header is missing, or when a
            secret file cannot be read. A missing oauth header leaves the
            server enabled.

        """
        request_mcp_headers = _get_mcp_headers_from_request(request)

        settings: list[MCPSettings] = []
        for server in configuration.mcp_servers:
            headers: dict[str, str] = {}
            enabled = not query_request.no_tools

            for name, value in server.authorization_headers.items():
                match value:
                    case constants.MCP_AUTH_KUBERNETES:
                        headers[name] = f"Bearer {token}"
                    case constants.MCP_AUTH_CLIENT | constants.MCP_AUTH_OAUTH:
                        try:
                            headers[name] = request_mcp_headers[server.name][name]
                        except KeyError:
                            enabled = enabled and value != constants.MCP_AUTH_CLIENT
                    case _:
                        try:
                            headers[name] = (
                                Path(value)
                                .expanduser()
                                .read_text(encoding="utf-8")
                                .strip()
                            )
                        except (OSError, UnicodeDecodeError) as error:
                            logger.warning(
                                "Secret file for server %s header %s could not be read: %s",
                                server.name,
                                name,
                                error,
                            )
                            enabled = False

            for propagated_header in server.headers:
                if not headers.get(propagated_header) and (
                    value := request.headers.get(propagated_header)
                ):
                    headers[propagated_header] = value

            settings.append(
                MCPSettings(
                    id=server.name, url=server.url, headers=headers, enabled=enabled
                )
            )

        return settings

    @classmethod
    def from_responses_request(
        cls, request: Request, responses_request: ResponsesRequest, token: str
    ) -> list[MCPSettings]:
        """Build MCP settings for every configured MCP server.

        Follows Responses API tool resolution, including the
        ``X-LCS-Merge-Server-Tools`` header. ``tool_choice`` of ``none``
        disables every server. Otherwise:

        * Header absent. Omitted ``tools`` enables every configured server.
          An explicit list enables only the MCP servers named in that list.
          Each tool's ``allowed_tools`` becomes the enabled tool names.
        * Header ``true``. Every configured server stays enabled, merged with
          the client tools. A client MCP tool whose ``server_label`` matches a
          configured server is rejected.

        An ``allowed_tools`` tool choice then narrows that selection. Headers
        are resolved the same way as a query. A missing client authorization
        header or an unreadable secret disables that server. A missing oauth
        header leaves it enabled.

        Parameters:
            request: Incoming HTTP request. Supplies the merge header, client
                MCP headers, and allowlisted headers to propagate.
            responses_request: Incoming Responses request. ``tools`` and
                ``tool_choice`` select servers.
            token: Authenticated user token. Used for ``kubernetes``
                authorization headers.

        Returns:
            One MCP setting per configured server. ``enabled`` is false when
            the server is not selected, when tools are disabled, when a client
            authorization header is missing, or when a secret file cannot be
            read. A list enables only those tool names.

        Raises:
            HTTPException: 409 when merging server tools and a client MCP tool
                uses a configured server label.

        """
        request_mcp_headers = _get_mcp_headers_from_request(request)

        settings: list[MCPSettings] = []

        if request.headers.get("X-LCS-Merge-Server-Tools", "").lower() == "true":
            for server in configuration.mcp_servers:
                headers: dict[str, str] = {}
                enabled = True

                for name, value in server.authorization_headers.items():
                    match value:
                        case constants.MCP_AUTH_KUBERNETES:
                            headers[name] = f"Bearer {token}"
                        case constants.MCP_AUTH_CLIENT | constants.MCP_AUTH_OAUTH:
                            try:
                                headers[name] = request_mcp_headers[server.name][name]
                            except KeyError:
                                enabled = enabled and value != constants.MCP_AUTH_CLIENT
                        case _:
                            try:
                                headers[name] = (
                                    Path(value)
                                    .expanduser()
                                    .read_text(encoding="utf-8")
                                    .strip()
                                )
                            except (OSError, UnicodeDecodeError) as error:
                                logger.warning(
                                    "Secret file for server %s header %s could not be read: %s",
                                    server.name,
                                    name,
                                    error,
                                )
                                enabled = False

                for propagated_header in server.headers:
                    if not headers.get(propagated_header) and (
                        value := request.headers.get(propagated_header)
                    ):
                        headers[propagated_header] = value

                settings.append(
                    MCPSettings(
                        id=server.name, url=server.url, headers=headers, enabled=enabled
                    )
                )

        for tool in responses_request.tools or []:
            if isinstance(tool, InputToolMCP):
                settings.append(
                    MCPSettings(
                        id=tool.server_label,
                        url=tool.server_url or "",
                        headers=_headers_for_client_tool(tool),
                        enabled=_enabled_from_allowed_tools(tool.allowed_tools),
                    )
                )

        return settings
