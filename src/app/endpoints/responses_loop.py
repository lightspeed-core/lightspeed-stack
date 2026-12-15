"""Responses endpoint using the agent loop."""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import StreamingResponse
from opentelemetry import trace

from authentication import get_auth_dependency
from authentication.interface import AuthTuple
from authorization.middleware import authorize
from models.api.requests.responses import ResponsesRequest
from models.api.responses.constants import UNAUTHORIZED_OPENAPI_EXAMPLES_WITH_MCP_OAUTH
from models.api.responses.error import (
    ConflictResponse,
    ForbiddenResponse,
    InternalServerErrorResponse,
    NotFoundResponse,
    PromptTooLongResponse,
    QuotaExceededResponse,
    ServiceUnavailableResponse,
    UnauthorizedResponse,
    UnprocessableEntityResponse,
)
from models.config import Action
from responses.handler import handle_responses
from responses.models.response import ResponseObject
from utils.mcp.mcp_headers import mcp_headers_dependency
from utils.types import Responses

logger_tracer = trace.get_tracer(__name__)
router = APIRouter(tags=["responses"])

responses_route_responses: Responses = {
    200: {
        "model": ResponseObject,
        "description": "Successful response",
    },
    401: UnauthorizedResponse.openapi_response(
        examples=UNAUTHORIZED_OPENAPI_EXAMPLES_WITH_MCP_OAUTH
    ),
    403: ForbiddenResponse.openapi_response(
        examples=["endpoint", "conversation read", "model override"]
    ),
    404: NotFoundResponse.openapi_response(
        examples=["model", "conversation", "provider", "prompt", "response"]
    ),
    409: ConflictResponse.openapi_response(
        examples=["mcp tool conflict", "file search conflict"]
    ),
    413: PromptTooLongResponse.openapi_response(examples=["context window exceeded"]),
    422: UnprocessableEntityResponse.openapi_response(),
    429: QuotaExceededResponse.openapi_response(),
    500: InternalServerErrorResponse.openapi_response(examples=["configuration"]),
    503: ServiceUnavailableResponse.openapi_response(examples=["kubernetes api"]),
}


@router.post(
    "/responses",
    responses=responses_route_responses,
    response_model=None,
    summary="Responses Endpoint Handler",
)
@authorize(Action.RESPONSES)
async def responses_loop_endpoint_handler(
    request: Request,
    responses_request: ResponsesRequest,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
    mcp_headers: dict[str, dict[str, str]] = Depends(mcp_headers_dependency),
    background_tasks: BackgroundTasks = BackgroundTasks(),
) -> ResponseObject | StreamingResponse:
    """
    Handle request to the /responses endpoint using the agent loop.

    Processes a POST request through a per-request agent and OpenResponses
    projector. Streaming and non-streaming share the same agent execution flow.
    This router is not mounted in the application yet.

    Returns:
        ResponseObject: Completed OpenResponses body (non-streaming).
        StreamingResponse: SSE-formatted OpenResponses stream events (streaming).
            - response.created event includes conversation attribute
            - response.completed event includes available_quotas attribute

    Raises:
        HTTPException:
            - 401: Unauthorized - Missing or invalid credentials
            - 403: Forbidden - Insufficient permissions or model override not allowed
            - 404: Not Found - Conversation, model, or provider not found
            - 413: Prompt too long - Prompt exceeded model's context window size
            - 422: Unprocessable Entity - Request validation failed
            - 429: Quota limit exceeded - The token quota for model or user has been exceeded
            - 500: Internal Server Error - Configuration not loaded or other server errors
            - 503: Service Unavailable - Unable to connect to a required backend

    """
    streaming = responses_request.stream
    with logger_tracer.start_as_current_span(
        "responses.handle_request",
        end_on_exit=not streaming,
    ) as root_span:
        try:
            return await handle_responses(
                request,
                responses_request,
                auth,
                mcp_headers,
                background_tasks,
                root_span,
            )
        except Exception:
            if streaming:
                root_span.end()
            raise
