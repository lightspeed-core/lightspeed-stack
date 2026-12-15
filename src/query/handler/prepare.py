"""Validate query requests and assemble state before an agent run."""

from dataclasses import replace
from datetime import UTC, datetime

from fastapi import Request
from opentelemetry import trace
from pydantic_ai import CancellationToken

from agent.types.settings import AgentSettings
from authentication.interface import AuthTuple
from configuration import configuration
from constants import (
    ENDPOINT_PATH_QUERY,
    ENDPOINT_PATH_STREAMING_QUERY,
    IMAGE_CONTENT_TYPES,
    MEDIA_TYPE_JSON,
)
from conversations.agent_history import AgentHistoryService
from conversations.agent_history.models import RunResolutionParams
from conversations.run_context import resolve_run_context
from models.api.requests import QueryRequest
from models.config import Action
from query.handler.types import PreparedQueryRun, QueryPrompt
from utils.endpoints import check_configuration_loaded
from utils.mcp.mcp_headers import McpHeaders
from utils.mcp.mcp_oauth_probe import check_mcp_auth
from utils.otel_tracing import (
    SpanAttributes,
    SpanEvents,
    add_span_event,
    anonymize_value,
    set_span_attributes,
)
from utils.query import (
    build_multimodal_input,
    prepare_input,
    validate_attachments_metadata,
    validate_model_provider_override,
)
from utils.quota_utils import check_tokens_available
from utils.shields import get_shields_for_request, validate_shield_ids_override
from utils.stream_interrupts import register_stream
from utils.suid import get_suid


def _prompt(query_request: QueryRequest) -> QueryPrompt:
    """Build the user prompt passed to the agent.

    Args:
        query_request: Client query request.

    Returns:
        Plain text, or a multimodal part list when the request includes images.

    """
    text = prepare_input(query_request)
    image_attachments = [
        attachment
        for attachment in (query_request.attachments or [])
        if attachment.content_type in IMAGE_CONTENT_TYPES
    ]
    if image_attachments:
        return build_multimodal_input(text, image_attachments)
    return text


def _settings(
    request: Request, query_request: QueryRequest, token: str
) -> AgentSettings:
    """Build agent settings for the query, including knowledge when tools are allowed.

    Args:
        request: Incoming HTTP request.
        query_request: Client query request.
        token: Authenticated user token.

    Returns:
        Settings used to construct the agent for this run.

    """
    settings = AgentSettings.from_query_request(request, query_request, token)
    if query_request.no_tools:
        settings.knowledge.sources = [
            replace(source, enabled=False) for source in settings.knowledge.sources
        ]
    return settings


def want_topic_summary(query_request: QueryRequest) -> bool:
    """Whether finalize should generate a title for a new conversation.

    Args:
        query_request: Client query request.

    Returns:
        True when the client asked for a topic summary and did not pass a conversation id.

    """
    return (
        bool(query_request.generate_topic_summary) and not query_request.conversation_id
    )


async def prepare_run(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    request: Request,
    query_request: QueryRequest,
    auth: AuthTuple,
    mcp_headers: McpHeaders,
    root_span: trace.Span,
    endpoint_path: str = ENDPOINT_PATH_QUERY,
) -> PreparedQueryRun:
    """Run validation, resolve storage, and return prepared run inputs.

    Args:
        request: Incoming HTTP request.
        query_request: Client query request.
        auth: Authenticated user context.
        mcp_headers: MCP authorization headers from the client.
        root_span: OpenTelemetry span for this request.
        endpoint_path: API path used for usage metrics labeling.

    Returns:
        Conversation resolution, settings, and prompt for execute.

    """
    check_configuration_loaded(configuration)
    started_at = datetime.now(UTC)
    user_id, _, _, token = auth
    set_span_attributes(
        root_span,
        {
            SpanAttributes.USER_ID: anonymize_value(user_id),
            SpanAttributes.INPUT: query_request.query,
            SpanAttributes.REQUEST_ATTACHMENTS_COUNT: (
                len(query_request.attachments) if query_request.attachments else 0
            ),
        },
    )

    await check_mcp_auth(configuration, mcp_headers, token, request.headers)
    check_tokens_available(configuration.quota_limiters, user_id)
    validate_model_provider_override(
        query_request.model,
        query_request.provider,
        request.state.authorized_actions,
    )
    validate_shield_ids_override(query_request, configuration)
    get_shields_for_request(configuration.shields, query_request.shield_ids)
    if query_request.attachments:
        validate_attachments_metadata(query_request.attachments)

    add_span_event(root_span, SpanEvents.VALIDATION_COMPLETED)

    resolved = await resolve_run_context(
        AgentHistoryService().store,
        RunResolutionParams(
            user_id=user_id,
            others_allowed=(
                Action.READ_OTHERS_CONVERSATIONS in request.state.authorized_actions
            ),
            store=True,
            conversation_id=query_request.conversation_id,
        ),
    )

    cancellation_token = CancellationToken()
    request_id = get_suid()
    if endpoint_path == ENDPOINT_PATH_STREAMING_QUERY:
        register_stream(
            request_id,
            user_id,
            cancellation_token,
            resolved.conversation_id or "",
        )

    return PreparedQueryRun(
        original_request=query_request,
        settings=_settings(request, query_request, token),
        resolved=resolved,
        prompt=_prompt(query_request),
        auth=auth,
        generate_topic_summary=want_topic_summary(query_request),
        started_at=started_at,
        endpoint_path=endpoint_path,
        request_id=request_id,
        media_type=query_request.media_type or MEDIA_TYPE_JSON,
        root_span=root_span,
        cancellation_token=cancellation_token,
    )
