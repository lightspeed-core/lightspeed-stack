"""Pre-run product steps and agent settings for a Responses request."""

from datetime import UTC, datetime
from typing import Any, Optional

from fastapi import BackgroundTasks, Request
from opentelemetry import trace
from pydantic_ai import CancellationToken
from pydantic_ai.messages import TextContent

from agent.types.settings import AgentSettings
from authentication.interface import AuthTuple
from configuration import configuration
from constants import ENDPOINT_PATH_RESPONSES
from conversations.agent_history import AgentHistoryService
from conversations.agent_history.models import RunResolutionParams
from conversations.run_context import resolve_run_context
from models.api.requests.responses import ResponsesRequest
from models.config import Action
from prompts import render_prompt
from responses.handler.types import PreparedResponsesRun
from responses.prompt import run_input_from_response_input
from responses.prompt.types import AgentUserPrompt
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
from utils.query import validate_model_provider_override
from utils.quota_utils import check_tokens_available
from utils.rh_identity import get_rh_identity_context
from utils.stream_interrupts import register_stream

_USER_AGENT_MAX_LENGTH = 128


def user_agent(request: Request) -> Optional[str]:
    """Read and sanitize the User-Agent header for telemetry.

    Args:
        request: Incoming HTTP request.

    Returns:
        Sanitized User-Agent string, or None when the header is missing or empty.

    """
    raw = request.headers.get("User-Agent", "")
    if not raw:
        return None
    sanitized = "".join(
        char for char in raw if ord(char) >= 32 and char not in ("\r", "\n")
    )
    sanitized = sanitized[:_USER_AGENT_MAX_LENGTH]
    return sanitized or None


def input_text(prompt: Optional[AgentUserPrompt]) -> str:
    """Collect visible text from the current agent user prompt.

    Args:
        prompt: Current user turn after Responses input is partitioned into
            prompt and history.

    Returns:
        Prompt text; empty when the turn has no user prompt or only media.

    """
    if prompt is None:
        return ""
    if isinstance(prompt, str):
        return prompt
    return "\n\n".join(part.content for part in prompt if isinstance(part, TextContent))


def attachment_count(prompt: Optional[AgentUserPrompt]) -> int:
    """Count non-text parts on the current agent user prompt.

    Args:
        prompt: Current user turn after Responses input is partitioned into
            prompt and history.

    Returns:
        Number of image, file, or other non-text content parts.

    """
    if prompt is None or isinstance(prompt, str):
        return 0
    return sum(1 for part in prompt if not isinstance(part, TextContent))


def merge_header_enabled(request: Request) -> bool:
    """Check whether the client requested merged server tools.

    Args:
        request: Incoming HTTP request.

    Returns:
        True when X-LCS-Merge-Server-Tools is set to true (case-insensitive).

    """
    return request.headers.get("X-LCS-Merge-Server-Tools", "").lower() == "true"


def want_topic_summary(responses_request: ResponsesRequest) -> bool:
    """Decide whether to generate a topic summary after this request.

    Topic summaries title a new stored conversation. They run only when the
    client asked for one, the turn will be persisted (store is true), and the
    client did not continue an existing thread via conversation or
    previous_response_id. A JSON null generate_topic_summary is treated as
    true, matching the previous Responses endpoint.

    Args:
        responses_request: OpenResponses request body.

    Returns:
        True when finalize should run a one-off summary for a new thread.

    """
    return all(
        (
            responses_request.store,
            responses_request.generate_topic_summary is not False,
            not responses_request.conversation,
            not responses_request.previous_response_id,
        )
    )


async def prepare_run(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
    request: Request,
    responses_request: ResponsesRequest,
    auth: AuthTuple,
    mcp_headers: McpHeaders,
    background_tasks: BackgroundTasks,
    root_span: trace.Span,
) -> PreparedResponsesRun:
    """Validate the request and build state needed to start an agent run.

    Args:
        request: Incoming HTTP request.
        responses_request: OpenResponses request body.
        auth: Authenticated user context.
        mcp_headers: Per-server MCP headers from the client.
        background_tasks: FastAPI background task registry for post-run work.
        root_span: OpenTelemetry span for this request.

    Returns:
        Resolved conversation, agent settings, and run inputs for execute.

    """
    check_configuration_loaded(configuration)
    started_at = datetime.now(UTC)
    user_id, _, _, token = auth
    run_input = run_input_from_response_input(responses_request.input)
    query_text = input_text(run_input.prompt)
    span_attributes: dict[SpanAttributes, Any] = {
        SpanAttributes.USER_ID: anonymize_value(user_id),
        SpanAttributes.INPUT: query_text,
        SpanAttributes.REQUEST_ATTACHMENTS_COUNT: attachment_count(run_input.prompt),
    }
    if responses_request.safety_identifier is not None:
        span_attributes[SpanAttributes.SAFETY_IDENTIFIER] = (
            responses_request.safety_identifier
        )
    set_span_attributes(root_span, span_attributes)

    await check_mcp_auth(configuration, mcp_headers, token, request.headers)
    check_tokens_available(configuration.quota_limiters, user_id)
    validate_model_provider_override(
        responses_request.model,
        None,
        request.state.authorized_actions,
    )

    resolved = await resolve_run_context(
        AgentHistoryService().store,
        RunResolutionParams(
            user_id=user_id,
            others_allowed=(
                Action.READ_OTHERS_CONVERSATIONS in request.state.authorized_actions
            ),
            store=responses_request.store,
            conversation_id=responses_request.conversation,
            previous_response_id=responses_request.previous_response_id,
        ),
    )

    # A streaming run can be interrupted through the interrupt endpoint under
    # its response id (LCORE-4767): register it before the first event goes
    # out, so an interrupt sent as soon as the client sees response.created
    # finds it. The token cancels the pydantic-ai run only; the stream still
    # ends with response.incomplete.
    cancellation_token: Optional[CancellationToken] = None
    if responses_request.stream:
        cancellation_token = CancellationToken()
        register_stream(
            resolved.run_id, user_id, cancellation_token, resolved.conversation_id
        )

    settings_request = responses_request.model_copy(deep=True)
    if resolved.conversation_id is not None:
        settings_request.conversation = resolved.conversation_id

    settings = AgentSettings.from_responses_request(request, settings_request, token)

    add_span_event(root_span, SpanEvents.VALIDATION_COMPLETED)

    return PreparedResponsesRun(
        original_request=settings_request,
        settings=settings,
        resolved=resolved,
        run_input=run_input,
        auth=auth,
        filter_server_tools=merge_header_enabled(request),
        generate_topic_summary=want_topic_summary(responses_request),
        started_at=started_at,
        endpoint_path=ENDPOINT_PATH_RESPONSES,
        background_tasks=background_tasks,
        rh_identity_context=get_rh_identity_context(request),
        user_agent=user_agent(request),
        cancellation_token=cancellation_token,
        input_text=query_text,
        root_span=root_span,
        rendered_prompt=render_prompt(settings_request.prompt),
    )
