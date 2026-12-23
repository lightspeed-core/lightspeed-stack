"""MCP server settings for an agent."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import Request

import constants
from configuration import configuration
from log import get_logger
from models.api.requests import AGUIForwardedProps, QueryRequest
from models.api.requests.responses import ResponsesRequest
from responses.models import AllowedToolsFilter, InputToolMCP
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


def _resolve_configured_headers(
    server_name: str,
    authorization_headers: dict[str, str],
    token: str,
    request_mcp_headers: dict[str, dict[str, str]],
) -> tuple[dict[str, str], bool]:
    """Resolve every configured authorization header for one MCP server.

    Parameters:
        server_name: Configured MCP server name.
        authorization_headers: Header names mapped to ``kubernetes``,
            ``client``, ``oauth``, or a secret file path.
        token: Authenticated user token. Used for ``kubernetes`` headers.
        request_mcp_headers: Client MCP headers keyed by server name, then
            header name.

    Returns:
        The resolved headers and whether those headers allow the server to
        stay enabled. ``kubernetes`` becomes a bearer token. ``client`` and
        ``oauth`` are copied from the request. The flag is false when a
        ``client`` header is missing or a secret file cannot be read. A
        missing ``oauth`` header does not clear it.

    """
    headers: dict[str, str] = {}
    valid = True
    for name, value in authorization_headers.items():
        match value:
            case constants.MCP_AUTH_KUBERNETES:
                headers[name] = f"Bearer {token}"
            case constants.MCP_AUTH_CLIENT | constants.MCP_AUTH_OAUTH:
                try:
                    headers[name] = request_mcp_headers[server_name][name]
                except KeyError:
                    valid = valid and value != constants.MCP_AUTH_CLIENT
            case _:
                try:
                    headers[name] = (
                        Path(value).expanduser().read_text(encoding="utf-8").strip()
                    )
                except (OSError, UnicodeDecodeError) as error:
                    logger.warning(
                        "Secret file for server %s header %s could not be read: %s",
                        server_name,
                        name,
                        error,
                    )
                    valid = False
    return headers, valid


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
            headers, valid = _resolve_configured_headers(
                server.name,
                server.authorization_headers,
                token,
                request_mcp_headers,
            )

            enabled = valid and not query_request.no_tools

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
        """Build MCP settings from configured servers and client MCP tools.

        ``tool_choice`` does not change the selection. Each client MCP tool
        is appended as a setting. Its ``allowed_tools`` becomes the enabled
        tool names, and its ``authorization`` is copied onto an
        ``Authorization`` header.

        When ``X-LCS-Merge-Server-Tools`` is ``true``, every configured
        server is included first and stays enabled. Headers for those
        servers are resolved the same way as a query. A missing client
        authorization header or an unreadable secret disables that
        configured server. A missing oauth header leaves it enabled.
        Without the header, configured servers are not included.

        Parameters:
            request: Incoming HTTP request. Supplies the merge header, client
                MCP headers, and allowlisted headers to propagate.
            responses_request: Incoming Responses request. Client MCP tools
                become settings. ``tool_choice`` is not read.
            token: Authenticated user token. Used for ``kubernetes``
                authorization headers.

        Returns:
            MCP settings for client tools, and for every configured server
            when merging. ``enabled`` is false when a configured server is
            missing a client authorization header or its secret file cannot
            be read. A list enables only those tool names.

        """
        request_mcp_headers = _get_mcp_headers_from_request(request)

        settings: list[MCPSettings] = []

        if request.headers.get("X-LCS-Merge-Server-Tools", "").lower() == "true":
            for server in configuration.mcp_servers:
                headers, valid = _resolve_configured_headers(
                    server.name,
                    server.authorization_headers,
                    token,
                    request_mcp_headers,
                )

                for propagated_header in server.headers:
                    if not headers.get(propagated_header) and (
                        value := request.headers.get(propagated_header)
                    ):
                        headers[propagated_header] = value

                settings.append(
                    MCPSettings(
                        id=server.name, url=server.url, headers=headers, enabled=valid
                    )
                )

        for tool in responses_request.tools or []:
            if isinstance(tool, InputToolMCP):
                settings.append(
                    MCPSettings(
                        id=tool.server_label,
                        url=tool.server_url,
                        headers=_headers_for_client_tool(tool),
                        enabled=_enabled_from_allowed_tools(tool.allowed_tools),
                    )
                )

        return settings

    @classmethod
    def from_agui_request(
        cls, request: Request, query_request: AGUIForwardedProps, token: str
    ) -> list[MCPSettings]:
        """Build MCP settings for every configured MCP server for an AG-UI request.

        Parameters:
            request: Incoming HTTP request. Supplies client MCP headers and
                allowlisted headers to propagate.
            query_request: Lightspeed options from the AG-UI request's
                ``forwardedProps``. ``no_tools`` disables every server.
            token: Authenticated user token. Used for ``kubernetes``
                authorization headers.

        Returns:
            One MCP setting per configured server, including that server's
            resolved headers. ``enabled`` is false when the request disables
            tools, when a client authorization header is missing, or when a
            secret file cannot be read. A missing oauth header leaves the
            server enabled.

        """
        request_mcp_headers = _get_mcp_headers_from_request(request)

        settings: list[MCPSettings] = []
        for server in configuration.mcp_servers:
            headers, valid = _resolve_configured_headers(
                server.name,
                server.authorization_headers,
                token,
                request_mcp_headers,
            )

            enabled = valid and not query_request.no_tools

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
