"""Utility functions for working with queries."""

import sqlite3
from datetime import UTC, datetime
from typing import Optional

import psycopg2
from fastapi import HTTPException
from ogx_client import ApiException
from openai._exceptions import APIStatusError as OpenAIAPIStatusError
from pydantic_ai.messages import ImageUrl, UserContent
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError

import constants
from app.database import get_session
from cache.cache_entry import CacheEntry
from cache.cache_error import CacheError
from configuration import configuration
from conversations.display_history.persistence.facade.agentic_turn import (
    store_agentic_turn,
)
from log import get_logger
from models.api.requests import QueryRequest
from models.api.responses.error import (
    AbstractErrorResponse,
    ForbiddenResponse,
    InternalServerErrorResponse,
    PromptTooLongResponse,
    QuotaExceededResponse,
    UnprocessableEntityResponse,
)
from models.common.agents import AgentTurnArtifacts
from models.common.query import Attachment
from models.common.turn_summary import TurnSummary
from models.config import Action
from models.database.conversations import UserConversation, UserTurn
from transcripts.transcripts import (
    create_transcript,
    create_transcript_metadata,
    store_transcript,
)
from utils.quota_utils import consume_tokens
from utils.redaction import redact_shell_history
from utils.suid import is_moderation_id, normalize_conversation_id
from utils.token_counter import TokenCounter

logger = get_logger(__name__)


def is_context_length_error(error_message: str) -> bool:
    """Check if an error message indicates a context length exceeded error.

    Args:
        error_message: The error message to check.

    Returns:
        True if the error indicates context length was exceeded.

    """
    msg_lower = error_message.lower()
    return "context_length" in msg_lower or "context length" in msg_lower


def store_conversation_into_cache(
    user_id: str,
    conversation_id: str,
    cache_entry: CacheEntry,
    skip_userid_check: bool,
    topic_summary: Optional[str],
) -> None:
    """
    Store one part of conversation into conversation history cache.

    If a conversation cache type is configured but the cache instance is not
    initialized, the function logs a warning and returns without persisting
    anything.

    Parameters:
    ----------
        user_id (str): Owner identifier used as the cache key.
        conversation_id (str): Conversation identifier used as the cache key.
        cache_entry (CacheEntry): Entry to insert or append to the conversation history.
        skip_userid_check (bool): When true, bypasses enforcing that the cache
                                   operation must match the user id.
        topic_summary (Optional[str]): Optional topic summary to store alongside
                                    the conversation; ignored if None or empty.

    Any <shell_history> blocks in the entry and topic summary are redacted
    before they are stored.

    """
    if configuration.conversation_cache_configuration.type is None:
        logger.warning("Conversation cache is not configured")
        return

    cache = configuration.conversation_cache
    if cache is None:
        logger.warning("Conversation cache configured but not initialized")
        return

    redacted_entry = CacheEntry.model_validate(
        redact_shell_history(cache_entry.model_dump())
    )
    cache.insert_or_append(user_id, conversation_id, redacted_entry, skip_userid_check)
    if topic_summary:
        cache.set_topic_summary(
            user_id,
            conversation_id,
            redact_shell_history(topic_summary),
            skip_userid_check,
        )


def validate_model_provider_override(
    model: Optional[str],
    provider: Optional[str],
    authorized_actions: set[Action] | frozenset[Action],
) -> None:
    """Validate whether model/provider overrides are allowed by RBAC.

    Args:
        model: Model identifier. In Responses API format, may be "provider/model".
        provider: Provider identifier (specified only when used in query endpoint).
        authorized_actions: Set of authorized actions for the caller.

    Raises:
        HTTPException: HTTP 403 if the request includes model/provider override and
        the caller lacks Action.MODEL_OVERRIDE permission.

    """
    has_override = provider is not None or (model is not None and "/" in model)
    if has_override and Action.MODEL_OVERRIDE not in authorized_actions:
        response = ForbiddenResponse.model_override()
        raise HTTPException(**response.model_dump())


def prepare_input(
    query_request: QueryRequest, inline_rag_context: Optional[str] = None
) -> str:
    """Prepare text input for moderation and Responses API.

    Takes the query text, appends any inline RAG context for the LLM call, then
    appends any text attachment content with type labels. Image attachments are
    skipped — they are handled separately as structured multimodal input.

    Args:
        query_request: The query request containing the query and optional attachments
        inline_rag_context: Optional RAG context to inject into the query before
            sending to the LLM. Passed separately to keep QueryRequest a pure public
            API model.

    Returns:
        str: The input text with RAG context and text attachments appended (if any)

    """
    input_text: str = query_request.query
    if inline_rag_context:
        input_text += f"\n\n{inline_rag_context}"
    if query_request.attachments:
        for attachment in query_request.attachments:
            if attachment.content_type in constants.IMAGE_CONTENT_TYPES:
                continue
            input_text += (
                f"\n\n[Attachment: {attachment.attachment_type}]\n{attachment.content}"
            )
    return input_text


def build_multimodal_input(
    text: str, image_attachments: list[Attachment]
) -> list[UserContent]:
    """Build a pydantic-ai multimodal prompt from text and image attachments.

    Constructs a list of UserContent items containing the text prompt followed
    by ImageUrl entries for each image attachment, using base64 data URLs.

    Args:
        text: The text portion of the input (query + RAG context + text attachments).
        image_attachments: Image attachments with base64-encoded content.

    Returns:
        List of UserContent items: the text string followed by ImageUrl objects.

    """
    parts: list[UserContent] = [text]
    for attachment in image_attachments:
        data_url = f"data:{attachment.content_type};base64,{attachment.content}"
        parts.append(ImageUrl(url=data_url, media_type=attachment.content_type))
    return parts


def store_query_results(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    user_id: str,
    conversation_id: str,
    model: str,
    started_at: str,
    completed_at: str,
    summary: TurnSummary,
    query: str,
    skip_userid_check: bool,
    attachments: Optional[list[Attachment]] = None,
    topic_summary: Optional[str] = None,
    artifacts: Optional[AgentTurnArtifacts] = None,
) -> None:
    """
    Store query results: transcript, conversation details, and cache.

    This function handles post-query storage operations including:
    - Storing transcripts (if enabled)
    - Persisting conversation details to database
    - Storing conversation in cache

    Args:
        user_id: The authenticated user ID
        conversation_id: The conversation ID
        model: The model identifier (provider/model format)
        started_at: ISO formatted timestamp when the request started
        completed_at: ISO formatted timestamp when the request completed
        summary: Summary of the turn including LLM response and tool calls
        query: The query text (persisted to transcript and cache)
        skip_userid_check: Whether to skip user ID validation
        attachments: Optional list of attachments (for transcript only)
        topic_summary: Optional topic summary for the conversation
        artifacts: Optional PAI run artifacts for agentic display history.

    Raises:
        HTTPException: On any database, cache, or IO errors during processing

    """
    provider_id, model_id = extract_provider_and_model_from_model_id(model)
    # Store transcript if enabled
    if is_transcripts_enabled():
        logger.info("Storing transcript")
        metadata = create_transcript_metadata(
            user_id=user_id,
            conversation_id=conversation_id,
            model_id=model_id,
            provider_id=provider_id,
            query_provider=provider_id,
            query_model=model_id,
        )
        transcript = create_transcript(
            metadata=metadata,
            redacted_query=query,
            summary=summary,
            attachments=attachments or [],
        )
        store_transcript(transcript)
    else:
        logger.debug("Transcript collection is disabled in the configuration")

    # Persist conversation details
    try:
        logger.info("Persisting conversation details")
        turn_number = persist_user_conversation_details(
            user_id=user_id,
            conversation_id=conversation_id,
            started_at=started_at,
            completed_at=completed_at,
            model_id=model_id,
            provider_id=provider_id,
            topic_summary=topic_summary,
            response_id=summary.id,
        )
    except SQLAlchemyError as e:
        logger.exception("Error persisting conversation details.")
        response = InternalServerErrorResponse.database_error()
        raise HTTPException(**response.model_dump()) from e

    if artifacts is not None and artifacts.is_recorded():
        store_agentic_turn(conversation_id, turn_number, artifacts.run, artifacts.deps)

    # Store conversation in cache
    cache_entry = CacheEntry(
        query=query,
        response=summary.llm_response,
        provider=provider_id,
        model=model_id,
        started_at=started_at,
        completed_at=completed_at,
        referenced_documents=summary.referenced_documents,
        tool_calls=summary.tool_calls,
        tool_results=summary.tool_results,
    )
    try:
        logger.info("Storing conversation in cache")
        store_conversation_into_cache(
            user_id=user_id,
            conversation_id=conversation_id,
            cache_entry=cache_entry,
            skip_userid_check=skip_userid_check,
            topic_summary=topic_summary,
        )
    except (CacheError, ValueError, psycopg2.Error, sqlite3.Error) as e:
        logger.exception("Error storing conversation in cache: %s", e)
        response = InternalServerErrorResponse.database_error()
        raise HTTPException(**response.model_dump()) from e


def consume_query_tokens(
    user_id: str,
    model_id: str,
    token_usage: TokenCounter,
) -> None:
    """Consume tokens from quota limiters for a query.

    This function handles token consumption with proper error handling.
    It should be called after token usage has been determined but before
    returning the response to the client (especially for streaming responses).

    Args:
        user_id: The authenticated user ID
        model_id: The full model identifier in "provider/model" format
        token_usage: TokenCounter object with input and output token counts

    Raises:
        HTTPException: On database errors during token consumption

    """
    provider, model = extract_provider_and_model_from_model_id(model_id)
    try:
        logger.info("Consuming tokens")
        consume_tokens(
            quota_limiters=configuration.quota_limiters,
            token_usage_history=configuration.token_usage_history,
            user_id=user_id,
            input_tokens=token_usage.input_tokens,
            output_tokens=token_usage.output_tokens,
            model_id=model,
            provider_id=provider,
        )
    except (psycopg2.Error, sqlite3.Error, ValueError) as e:
        logger.exception("Error consuming tokens: %s", e)
        response = InternalServerErrorResponse.database_error()
        raise HTTPException(**response.model_dump()) from e


def consume_summarization_tokens(
    user_id: str,
    model_id: str,
    summarization_usage: TokenCounter,
) -> None:
    """Consume the tokens of an LLM call compaction made for a request.

    Compaction summarizes older turns with LLM calls of its own, and the
    provider bills them. Each is charged as soon as it returned and not with
    the turn, so that it is charged also when the turn is blocked, fails or
    is interrupted. Nothing is consumed for a call the provider reported no
    usage for.

    Parameters:
        user_id: The authenticated user ID.
        model_id: The full model identifier in "provider/model" format.
        summarization_usage: The token usage the provider reported.

    Raises:
        HTTPException: On database errors during token consumption.

    """
    if summarization_usage.input_tokens or summarization_usage.output_tokens:
        consume_query_tokens(
            user_id=user_id, model_id=model_id, token_usage=summarization_usage
        )


def is_transcripts_enabled() -> bool:
    """Check if transcripts is enabled.

    Returns:
        bool: True if transcripts is enabled, False otherwise.

    """
    transcripts_enabled: bool = (
        configuration.user_data_collection_configuration.transcripts_enabled
    )
    return transcripts_enabled


def persist_user_conversation_details(
    user_id: str,
    conversation_id: str,
    started_at: str,
    completed_at: str,
    model_id: str,
    provider_id: str,
    topic_summary: Optional[str],
    response_id: str,
) -> int:
    """Associate conversation to user in the database.

    Args:
        user_id: The authenticated user ID
        conversation_id: The conversation ID
        started_at: The timestamp when the conversation started
        completed_at: The timestamp when the conversation completed
        model_id: The model identifier
        provider_id: The provider identifier
        topic_summary: Optional topic summary for the conversation; any
            <shell_history> blocks are redacted before it is stored
        response_id: Response ID for the conversation

    Returns:
        The turn number assigned to the new UserTurn row.

    """
    # Normalize the conversation ID (strip 'conv_' prefix if present)
    normalized_id = normalize_conversation_id(conversation_id)
    logger.debug(
        "persist_user_conversation_details - original conv_id: %s, normalized: %s, user: %s",
        conversation_id,
        normalized_id,
        user_id,
    )

    with get_session() as session:
        existing_conversation = (
            session.query(UserConversation).filter_by(id=normalized_id).first()
        )
        if not existing_conversation:
            conversation = UserConversation(
                id=normalized_id,
                user_id=user_id,
                last_used_model=model_id,
                last_used_provider=provider_id,
                topic_summary=redact_shell_history(topic_summary or ""),
                message_count=1,
                # For new conversation either current response or None if moderation-blocked
                last_response_id=(
                    response_id if not is_moderation_id(response_id) else None
                ),
            )
            session.add(conversation)
            logger.debug(
                "Associated conversation %s to user %s", normalized_id, user_id
            )
        else:
            existing_conversation.last_used_model = model_id
            existing_conversation.last_used_provider = provider_id
            existing_conversation.last_message_at = datetime.now(UTC)
            existing_conversation.message_count += 1
            logger.debug(
                "Updating existing conversation in DB - ID: %s, User: %s, Messages: %d",
                normalized_id,
                user_id,
                existing_conversation.message_count,
            )
            # Update last response id only if not moderation-blocked
            if not is_moderation_id(response_id):
                existing_conversation.last_response_id = response_id

        max_turn_number = (
            session.query(func.max(UserTurn.turn_number))
            .filter_by(conversation_id=normalized_id)
            .scalar()
        )
        turn_number = (max_turn_number or 0) + 1
        turn = UserTurn(
            conversation_id=normalized_id,
            turn_number=turn_number,
            started_at=datetime.fromisoformat(started_at),
            completed_at=datetime.fromisoformat(completed_at),
            provider=provider_id,
            model=model_id,
            response_id=response_id,
        )
        session.add(turn)
        logger.debug(
            "Created conversation turn - Conversation: %s, Turn: %d",
            normalized_id,
            turn_number,
        )

        session.commit()
        logger.debug(
            "Successfully committed conversation %s to database", normalized_id
        )
        return turn_number


def update_conversation_topic_summary(
    conversation_id: str,
    topic_summary: str,
    user_id: Optional[str] = None,
    skip_userid_check: bool = False,
) -> None:
    """Update topic_summary for an existing conversation in DB and optionally cache.

    Args:
        conversation_id: The conversation ID (normalized or with conv_ prefix).
        topic_summary: The topic summary to store; any <shell_history>
            blocks are redacted before it is stored.
        user_id: Optional user ID for cache update; when provided with cache
            configured, also updates the conversation cache.
        skip_userid_check: Whether to skip user ID validation for cache operations.

    """
    topic_summary = redact_shell_history(topic_summary)
    normalized_id = normalize_conversation_id(conversation_id)
    with get_session() as session:
        existing = session.query(UserConversation).filter_by(id=normalized_id).first()
        if existing:
            existing.topic_summary = topic_summary
            session.commit()
            logger.debug("Updated topic summary for conversation %s", normalized_id)
        else:
            logger.debug(
                "No conversation found for topic summary update: id=%s, "
                "topic_summary_len=%d",
                normalized_id,
                len(topic_summary),
            )

    if (
        user_id
        and configuration.conversation_cache_configuration.type is not None
        and configuration.conversation_cache is not None
    ):
        try:
            configuration.conversation_cache.set_topic_summary(
                user_id, conversation_id, topic_summary, skip_userid_check
            )
        except Exception as e:  # pylint: disable=broad-except  # noqa: BLE001
            logger.warning(
                "Failed to update topic summary in cache for %s: %s",
                normalized_id,
                e,
            )


def validate_attachments_metadata(attachments: list[Attachment]) -> None:
    """Validate the attachments metadata provided in the request.

    Raises:
        HTTPException: If any attachment has an invalid type or content type,
        an HTTP 422 error is raised.

    """
    for attachment in attachments:
        if attachment.attachment_type not in constants.ATTACHMENT_TYPES:
            message = (
                f"Invalid attachment type {attachment.attachment_type}: "
                f"must be one of {constants.ATTACHMENT_TYPES}"
            )
            logger.error(message)
            response = UnprocessableEntityResponse(
                response="Invalid attribute value", cause=message
            )
            raise HTTPException(**response.model_dump())
        if attachment.content_type not in constants.ATTACHMENT_CONTENT_TYPES:
            message = (
                f"Invalid attachment content type {attachment.content_type}: "
                f"must be one of {constants.ATTACHMENT_CONTENT_TYPES}"
            )
            logger.error(message)
            response = UnprocessableEntityResponse(
                response="Invalid attribute value", cause=message
            )
            raise HTTPException(**response.model_dump())


def extract_provider_and_model_from_model_id(model_id: str) -> tuple[str, str]:
    """Extract model and provider from model ID.

    Args:
        model_id: The model ID to extract from.

    Returns:
        tuple[str, str]: The provider and model.

    """
    split = model_id.split("/", 1)
    if len(split) == 2:
        return split[0], split[1]
    return "", model_id


def normalize_vertex_ai_model_id(model_id: str) -> str:
    """Normalize Vertex AI model ID to work around OGX 0.6.x bug.

    OGX 0.6.x has a bug in the inline::meta-reference responses provider
    where it normalizes model IDs before checking against allowed_models, but doesn't
    normalize the allowed_models list itself. This causes Vertex AI models to fail
    validation because:
    - Model is registered as: publishers/google/models/gemini-2.5-flash
    - OGX strips to: google/gemini-2.5-flash internally
    - Checks against allowed list: ['publishers/google/models/gemini-2.5-flash']
    - Mismatch → 500 error

    This workaround strips the publishers/google/models/ prefix to match what
    OGX expects internally.

    Fixed in OGX 0.7.0 via https://github.com/ogx-ai/ogx/pull/5169

    Args:
        model_id: The model ID, possibly in Vertex AI format

    Returns:
        Normalized model ID with Vertex AI prefix stripped if present

    """
    if model_id.startswith("publishers/google/models/"):
        return model_id.replace("publishers/google/models/", "google/", 1)
    return model_id


def is_resource_exhausted_error(error_message: str) -> bool:
    """Detect Vertex AI RESOURCE_EXHAUSTED errors wrapped as 500 by OGX.

    OGX's remote::vertexai provider translates Vertex AI's 429
    RESOURCE_EXHAUSTED into a generic 500 InternalServerError, losing the
    original status code.  The original gRPC status name is preserved in
    the error message, so we match on that.

    Args:
        error_message: The error message to inspect.

    Returns:
        True if the message indicates a wrapped RESOURCE_EXHAUSTED error.

    """
    return "resource_exhausted" in error_message.lower()


def handle_known_apistatus_errors(
    error: ApiException | OpenAIAPIStatusError, model_id: str
) -> AbstractErrorResponse:
    """Handle known API status errors from both OGX and OpenAI.

    Args:
        error: The API status error to handle (can be from OGX or OpenAI).
        model_id: The model ID for quota exceeded responses.

    Returns:
        AbstractErrorResponse: The error response model.

    """
    error_message = getattr(error, "message", str(error))
    if is_context_length_error(error_message):
        return PromptTooLongResponse(model=model_id)
    status = error.status if isinstance(error, ApiException) else error.status_code
    if status == 429:
        return QuotaExceededResponse.model(model_id)
    if is_resource_exhausted_error(error_message):
        logger.warning(
            "Detected RESOURCE_EXHAUSTED in error message with status %d; treating "
            "as 429 (OGX wraps Vertex AI 429 as 500)",
            error.status_code,
        )
        return QuotaExceededResponse.model(model_id)
    return InternalServerErrorResponse.generic()
