"""Public entry point for the query agent-loop adapter."""

from typing import Literal, overload

from fastapi import Request
from fastapi.responses import StreamingResponse
from opentelemetry import trace

from authentication.interface import AuthTuple
from constants import ENDPOINT_PATH_QUERY, ENDPOINT_PATH_STREAMING_QUERY
from models.api.requests import QueryRequest
from models.api.responses.successful import QueryResponse
from query.handler.prepare import prepare_run
from query.handler.query import non_streaming_response
from utils.mcp.mcp_headers import McpHeaders


@overload
async def handle_query(  # pylint: disable=too-many-arguments
    request: Request,
    query_request: QueryRequest,
    auth: AuthTuple,
    mcp_headers: McpHeaders,
    root_span: trace.Span,
    *,
    stream: Literal[False] = False,
) -> QueryResponse: ...


@overload
async def handle_query(  # pylint: disable=too-many-arguments
    request: Request,
    query_request: QueryRequest,
    auth: AuthTuple,
    mcp_headers: McpHeaders,
    root_span: trace.Span,
    *,
    stream: Literal[True],
) -> StreamingResponse: ...


async def handle_query(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    request: Request,
    query_request: QueryRequest,
    auth: AuthTuple,
    mcp_headers: McpHeaders,
    root_span: trace.Span,
    *,
    stream: bool = False,
) -> QueryResponse | StreamingResponse:
    """Prepare and run a query through the agent loop.

    Streaming and non-streaming share the same agent event stream. The
    projector either encodes Server-Sent Events or buffers the final body.

    Args:
        request: Incoming HTTP request.
        query_request: Query body.
        auth: Authenticated user tuple.
        mcp_headers: Per-server MCP headers from the client.
        root_span: OpenTelemetry root span for the request.
        stream: When True, encode native events as SSE instead of one JSON body.

    Returns:
        Completed query response, or a streaming SSE response when stream.

    """
    prepared = await prepare_run(
        request,
        query_request,
        auth,
        mcp_headers,
        root_span,
        endpoint_path=(
            ENDPOINT_PATH_STREAMING_QUERY if stream else ENDPOINT_PATH_QUERY
        ),
    )
    if stream:
        raise NotImplementedError(
            "Streaming is provided by query.handler.streaming in the stacked PR."
        )
    return await non_streaming_response(prepared)
