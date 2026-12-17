"""Public entry point for the Responses agent-loop adapter."""

from fastapi import BackgroundTasks, Request
from fastapi.responses import StreamingResponse
from opentelemetry import trace

from authentication.interface import AuthTuple
from models.api.requests.responses import ResponsesRequest
from responses.handler.execute import non_streaming_response, stream_response
from responses.handler.prepare import prepare_run
from responses.models.response import ResponseObject
from utils.mcp.mcp_headers import McpHeaders


async def handle_responses(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    request: Request,
    responses_request: ResponsesRequest,
    auth: AuthTuple,
    mcp_headers: McpHeaders,
    background_tasks: BackgroundTasks,
    root_span: trace.Span,
) -> ResponseObject | StreamingResponse:
    """Prepare and run a Responses request through the agent loop.

    Streaming and non-streaming share the same agent event stream. The
    projector either encodes Server-Sent Events or buffers the final body.

    Args:
        request: Incoming HTTP request.
        responses_request: OpenResponses request body.
        auth: Authenticated user tuple.
        mcp_headers: Per-server MCP headers from the client.
        background_tasks: FastAPI background task registry for post-run work.
        root_span: OpenTelemetry root span for the request.

    Returns:
        Completed OpenResponses response, or a streaming SSE response.

    Raises:
        HTTPException: When prepare or execute steps reject the request.

    """
    prepared = await prepare_run(
        request,
        responses_request,
        auth,
        mcp_headers,
        background_tasks,
        root_span,
    )
    if responses_request.stream:
        return await stream_response(prepared)
    return await non_streaming_response(prepared)
