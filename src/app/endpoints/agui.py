"""Handler for the AG-UI (Agent-User Interaction) protocol streaming endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from opentelemetry import trace
from pydantic_ai.ui import SSE_CONTENT_TYPE

from agent.factory import AgentFactory, AgentSettings
from agui.adapter import HistoryAwareAGUIAdapter
from agui.run_resolution import resolve_server_mode_run
from agui.run_stream import run_agui_stream
from agui.run_tracing import root_span_attributes
from authentication import get_auth_dependency
from authentication.interface import AuthTuple
from authorization.middleware import authorize
from configuration import AppConfig, configuration
from log import get_logger
from models.api.requests.agui import AGUIRunAgentInput
from models.api.responses.constants import UNAUTHORIZED_OPENAPI_EXAMPLES_WITH_MCP_OAUTH
from models.api.responses.error import (
    BadRequestResponse,
    ConflictResponse,
    ForbiddenResponse,
    InternalServerErrorResponse,
    NotFoundResponse,
    QuotaExceededResponse,
    ServiceUnavailableResponse,
    UnauthorizedResponse,
    UnprocessableEntityResponse,
)
from models.api.responses.successful import AGUIResponse
from models.config import Action
from utils.endpoints import (
    check_configuration_loaded,
)
from utils.mcp.mcp_headers import McpHeaders, mcp_headers_dependency
from utils.mcp.mcp_oauth_probe import check_mcp_auth
from utils.otel_tracing import SpanEvents, add_span_event, set_span_attributes
from utils.query import validate_model_provider_override
from utils.quota_utils import check_tokens_available
from utils.types import Responses

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)
router = APIRouter(tags=["agui"])

agui_responses: Responses = {
    200: AGUIResponse.openapi_response(),
    400: BadRequestResponse.openapi_response(examples=["conversation_id"]),
    401: UnauthorizedResponse.openapi_response(
        examples=UNAUTHORIZED_OPENAPI_EXAMPLES_WITH_MCP_OAUTH
    ),
    403: ForbiddenResponse.openapi_response(examples=["endpoint", "model override"]),
    404: NotFoundResponse.openapi_response(examples=["model", "provider"]),
    409: ConflictResponse.openapi_response(examples=["run id", "thread"]),
    422: UnprocessableEntityResponse.openapi_response(
        examples=["server mode unavailable", "unknown tool call"]
    ),
    429: QuotaExceededResponse.openapi_response(),
    500: InternalServerErrorResponse.openapi_response(examples=["configuration"]),
    503: ServiceUnavailableResponse.openapi_response(
        examples=["OGX", "kubernetes api"]
    ),
}


# A tweak version of validate_shield_ids_override from src/utils/shields.py, instead of
# requiring a QueryRequest, we only need a list of shield id.
def _validate_shield_ids_override(
    shield_ids: list[str] | None,
    config: AppConfig,
) -> None:
    shield_ids_override_disabled = (
        config.customization is not None
        and config.customization.disable_shield_ids_override
    )
    if shield_ids_override_disabled and shield_ids is not None:
        response = UnprocessableEntityResponse(
            response="Shield IDs customization is disabled",
            cause=(
                "This instance does not support customizing shield IDs in the "
                "query request (disable_shield_ids_override is set). Please remove the "
                "shield_ids field from your request."
            ),
        )
        raise HTTPException(**response.model_dump())


@router.post(
    "/agui",
    response_class=StreamingResponse,
    responses=agui_responses,
    summary="AG-UI Streaming Query Endpoint Handler",
)
@authorize(Action.AGUI)
async def agui_endpoint_handler(
    request: Request,
    # We rely on FastAPI's standard request validation instead of
    # AGUIAdapter.build_run_input() — this gives us typed schema generation, consistent
    # error handling (422 instead of silent data loss), and aligns with how every other
    # endpoint in the project works. Forward-compat shimming is handled by keeping
    # ag-ui-protocol up to date.
    run_input: AGUIRunAgentInput,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
    mcp_headers: McpHeaders = Depends(mcp_headers_dependency),
) -> StreamingResponse:
    """Handle AG-UI streaming query requests.

    Starts the ``agui.handle_request`` root span. If a check fails before
    streaming starts, the span ends here; otherwise the returned stream owns
    it and ends it when the run finishes.
    """
    root_span = tracer.start_span("agui.handle_request")
    try:
        with trace.use_span(  # pylint: disable=not-context-manager
            root_span, end_on_exit=False
        ):
            return await _handle_agui_with_tracing(
                request, run_input, auth, mcp_headers, root_span
            )
    except Exception:
        root_span.end()
        raise


async def _handle_agui_with_tracing(  # pylint: disable=too-many-locals
    request: Request,
    run_input: AGUIRunAgentInput,
    auth: AuthTuple,
    mcp_headers: McpHeaders,
    root_span: trace.Span,
) -> StreamingResponse:
    """Validate an AG-UI request and start its traced agent run.

    Parameters:
        request: The incoming HTTP request.
        run_input: The AG-UI run input sent by the client.
        auth: Authentication tuple (user_id, username, skip_check, token).
        mcp_headers: Headers to be passed to MCP servers.
        root_span: The ``agui.handle_request`` span for this request.

    Returns:
        StreamingResponse carrying the encoded AG-UI event stream.

    Raises:
        HTTPException: On configuration, MCP auth, quota, or override errors.

    """
    accept = request.headers.get("accept", SSE_CONTENT_TYPE)

    lsp = run_input.forwarded_props

    check_configuration_loaded(configuration)

    user_id, _user_name, _skip_userid_check, token = auth

    set_span_attributes(root_span, root_span_attributes(user_id, run_input))

    # Check MCP Auth
    await check_mcp_auth(configuration, mcp_headers, token, request.headers)

    # Check token availability
    check_tokens_available(configuration.quota_limiters, user_id)

    # Enforce RBAC: optionally disallow overriding model/provider in requests
    validate_model_provider_override(
        lsp.model, lsp.provider, request.state.authorized_actions
    )

    _validate_shield_ids_override(lsp.shield_ids, configuration)

    add_span_event(root_span, SpanEvents.VALIDATION_COMPLETED)

    agent_settings = AgentSettings.from_agui_request(request, lsp, token)
    agent = await AgentFactory.create_agent(agent_settings)
    resolved_run = await resolve_server_mode_run(request, run_input, user_id)
    # Server mode clients send only new messages, so a tool result may answer
    # a tool call that is only in the stored history.
    adapter = HistoryAwareAGUIAdapter(
        agent=agent,
        run_input=run_input,
        accept=accept,
        stored_history=resolved_run.message_history if resolved_run else [],
    )

    event_stream = run_agui_stream(
        adapter,
        user_id=user_id,
        provider_id=agent_settings.provider,
        model_id=agent_settings.model,
        resolved_run=resolved_run,
        root_span=root_span,
    )

    return StreamingResponse(adapter.encode_stream(event_stream), media_type=accept)
