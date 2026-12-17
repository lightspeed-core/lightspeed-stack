"""Map MCP probe domain errors to OpenAPI HTTP error bodies."""

from collections.abc import Callable
from typing import Final

from fastapi import Request
from fastapi.responses import JSONResponse

from agent.types.errors.mcp import (
    MCPAuthError,
    MCPConnectionError,
    MCPDuplicateError,
    MCPError,
    MCPHealthError,
)
from app.exceptions.base import module_exception_handler
from models.api.responses.error import (
    ConflictResponse,
    ServiceUnavailableResponse,
    UnauthorizedResponse,
)
from models.api.responses.error.bases import AbstractErrorResponse


def _mcp_auth(_request: Request, exc: MCPAuthError) -> UnauthorizedResponse:
    """Build HTTP 401 when an MCP server rejected credentials."""
    url = exc.url or "unknown"
    return UnauthorizedResponse(cause=f"MCP server at {url} requires authentication")


def _mcp_connection(
    _request: Request, exc: MCPConnectionError
) -> ServiceUnavailableResponse:
    """Build HTTP 503 when an MCP server could not be reached."""
    return _mcp_unavailable(exc)


def _mcp_health(_request: Request, exc: MCPHealthError) -> ServiceUnavailableResponse:
    """Build HTTP 503 when an MCP server failed its health check."""
    return _mcp_unavailable(exc)


def _mcp_unavailable(exc: MCPError) -> ServiceUnavailableResponse:
    """Build a service-unavailable body for a failed MCP server."""
    server_id = exc.capability_id or "unknown"
    return ServiceUnavailableResponse(
        backend_name=f"MCP server {server_id!r}",
        cause=exc.message,
    )


def _mcp_duplicate(_request: Request, exc: MCPDuplicateError) -> ConflictResponse:
    """Build HTTP 409 when two enabled MCP servers share an id."""
    server_id = exc.capability_id or "unknown"
    return ConflictResponse(resource="mcp server", resource_id=server_id)


MCP_HTTP_MAPPINGS: Final[dict[type[MCPError], Callable[..., AbstractErrorResponse]]] = {
    MCPAuthError: _mcp_auth,
    MCPConnectionError: _mcp_connection,
    MCPHealthError: _mcp_health,
    MCPDuplicateError: _mcp_duplicate,
}

_base_mcp_exception_handler = module_exception_handler(MCP_HTTP_MAPPINGS)


def mcp_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Translate MCP domain errors and forward OAuth challenges when present."""
    response = _base_mcp_exception_handler(request, exc)
    if isinstance(exc, MCPAuthError) and exc.www_authenticate:
        response.headers["WWW-Authenticate"] = exc.www_authenticate
    return response
