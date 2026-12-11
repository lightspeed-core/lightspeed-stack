"""Handler for REST API calls to manage conversation history."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from opentelemetry import trace

from authentication import get_auth_dependency
from authorization.middleware import authorize
from cache.cache_entry import CacheEntry
from configuration import configuration
from conversations.display_history.persistence.facade.conversation import (
    list_conversations as list_user_conversations,
)
from log import get_logger
from models.api.requests import ConversationUpdateRequest
from models.api.responses.constants import UNAUTHORIZED_OPENAPI_EXAMPLES
from models.api.responses.error import (
    BadRequestResponse,
    ForbiddenResponse,
    InternalServerErrorResponse,
    NotFoundResponse,
    ServiceUnavailableResponse,
    UnauthorizedResponse,
)
from models.api.responses.successful import (
    ConversationDeleteResponse,
    ConversationResponse,
    ConversationsListResponseV2,
    ConversationUpdateResponse,
)
from models.common import (
    ConversationListItemV2,
    ConversationTurn,
    Message,
)
from models.config import Action
from utils.endpoints import check_configuration_loaded
from utils.redaction import redact_shell_history
from utils.suid import check_suid
from utils.types import Responses

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)
router = APIRouter(tags=["conversations_v2"])


conversation_get_responses: Responses = {
    200: ConversationResponse.openapi_response(),
    400: BadRequestResponse.openapi_response(examples=["conversation_id"]),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    404: NotFoundResponse.openapi_response(examples=["conversation"]),
    500: InternalServerErrorResponse.openapi_response(
        examples=["conversation cache", "configuration"]
    ),
    503: ServiceUnavailableResponse.openapi_response(examples=["kubernetes api"]),
}

conversation_delete_responses: Responses = {
    200: ConversationDeleteResponse.openapi_response(),
    400: BadRequestResponse.openapi_response(examples=["conversation_id"]),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    500: InternalServerErrorResponse.openapi_response(
        examples=["conversation cache", "configuration"]
    ),
    503: ServiceUnavailableResponse.openapi_response(examples=["kubernetes api"]),
}

conversations_list_responses: Responses = {
    200: ConversationsListResponseV2.openapi_response(),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    500: InternalServerErrorResponse.openapi_response(
        examples=["conversation cache", "configuration"]
    ),
    503: ServiceUnavailableResponse.openapi_response(examples=["kubernetes api"]),
}

conversation_update_responses: Responses = {
    200: ConversationUpdateResponse.openapi_response(),
    400: BadRequestResponse.openapi_response(examples=["conversation_id"]),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    404: NotFoundResponse.openapi_response(examples=["conversation"]),
    500: InternalServerErrorResponse.openapi_response(
        examples=["conversation cache", "configuration"]
    ),
    503: ServiceUnavailableResponse.openapi_response(examples=["kubernetes api"]),
}


@router.get("/conversations", responses=conversations_list_responses)
@authorize(Action.LIST_CONVERSATIONS)
async def get_conversations_list_endpoint_handler(
    request: Request,  # pylint: disable=unused-argument
    auth: Any = Depends(get_auth_dependency()),
) -> ConversationsListResponseV2:
    """Handle request to retrieve all conversations for the authenticated user."""
    with tracer.start_as_current_span("conversations_v2.list") as span:
        check_configuration_loaded(configuration)

        user_id = auth[0]

        logger.info("Retrieving conversations for user %s", user_id)

        skip_userid_check = auth[2]

        if configuration.conversation_cache_configuration.type is None:
            logger.warning("Conversation cache is not configured")
            response = InternalServerErrorResponse.cache_unavailable()
            raise HTTPException(**response.model_dump())

        cached_conversations = configuration.conversation_cache.list(
            user_id, skip_userid_check
        )
        envelope_by_id = {
            row.conversation_id: row
            for row in list_user_conversations(user_id, others_allowed=False)
        }

        response_conversations: list[ConversationListItemV2] = []
        for cached_conversation in cached_conversations:
            row = envelope_by_id.get(cached_conversation.conversation_id)
            response_conversations.append(
                ConversationListItemV2.model_construct(
                    conversation_id=cached_conversation.conversation_id,
                    created_at=(
                        row.created_at.isoformat() if row and row.created_at else None
                    ),
                    last_message_at=(
                        row.last_turn_at.isoformat()
                        if row and row.last_turn_at
                        else None
                    ),
                    message_count=row.turn_count if row else None,
                    last_used_model=row.last_used_model if row else None,
                    last_used_provider=row.last_used_provider if row else None,
                    topic_summary=cached_conversation.topic_summary,
                    last_message_timestamp=cached_conversation.last_message_timestamp,
                )
            )

        logger.info(
            "Conversations for user %s: %s", user_id, len(response_conversations)
        )

        span.set_attribute("conversations.count", len(response_conversations))
        return ConversationsListResponseV2(conversations=response_conversations)


@router.get(
    "/conversations/{conversation_id}",
    responses=conversation_get_responses,
)
@authorize(Action.GET_CONVERSATION)
async def get_conversation_endpoint_handler(
    request: Request,  # pylint: disable=unused-argument
    conversation_id: str,
    auth: Any = Depends(get_auth_dependency()),
) -> ConversationResponse:
    """Handle request to retrieve a conversation identified by its ID."""
    with tracer.start_as_current_span("conversations_v2.get") as span:
        check_configuration_loaded(configuration)
        check_valid_conversation_id(conversation_id)

        user_id = auth[0]
        logger.info("Retrieving conversation %s for user %s", conversation_id, user_id)

        skip_userid_check = auth[2]

        if configuration.conversation_cache_configuration.type is None:
            logger.warning("Conversation cache is not configured")
            response = InternalServerErrorResponse.cache_unavailable()
            raise HTTPException(**response.model_dump())

        check_conversation_existence(user_id, conversation_id)

        conversation = configuration.conversation_cache.get(
            user_id, conversation_id, skip_userid_check
        )
        # Each entry in conversation is a single turn
        chat_history: list[ConversationTurn] = [
            build_conversation_turn_from_cache_entry(entry) for entry in conversation
        ]

        span.set_attribute("conversations.found", True)
        span.set_attribute("conversations.turns.count", len(chat_history))
        return ConversationResponse(
            conversation_id=conversation_id, chat_history=chat_history
        )


@router.delete(
    "/conversations/{conversation_id}", responses=conversation_delete_responses
)
@authorize(Action.DELETE_CONVERSATION)
async def delete_conversation_endpoint_handler(
    request: Request,  # pylint: disable=unused-argument
    conversation_id: str,
    auth: Any = Depends(get_auth_dependency()),
) -> ConversationDeleteResponse:
    """Handle request to delete a conversation by ID."""
    with tracer.start_as_current_span("conversations_v2.delete") as span:
        check_configuration_loaded(configuration)
        check_valid_conversation_id(conversation_id)

        user_id = auth[0]
        logger.info("Deleting conversation %s for user %s", conversation_id, user_id)

        skip_userid_check = auth[2]

        if configuration.conversation_cache_configuration.type is None:
            logger.warning("Conversation cache is not configured")
            response = InternalServerErrorResponse.cache_unavailable()
            raise HTTPException(**response.model_dump())

        logger.info("Deleting conversation %s for user %s", conversation_id, user_id)
        deleted = configuration.conversation_cache.delete(
            user_id, conversation_id, skip_userid_check
        )
        span.set_attribute("conversations.deleted", deleted)
        return ConversationDeleteResponse(
            deleted=deleted, conversation_id=conversation_id
        )


@router.put("/conversations/{conversation_id}", responses=conversation_update_responses)
@authorize(Action.UPDATE_CONVERSATION)
async def update_conversation_endpoint_handler(
    conversation_id: str,
    update_request: ConversationUpdateRequest,
    auth: Any = Depends(get_auth_dependency()),
) -> ConversationUpdateResponse:
    """Handle request to update a conversation topic summary by ID."""
    with tracer.start_as_current_span("conversations_v2.update") as span:
        check_configuration_loaded(configuration)
        check_valid_conversation_id(conversation_id)

        user_id = auth[0]
        logger.info(
            "Updating topic summary for conversation %s for user %s",
            conversation_id,
            user_id,
        )

        skip_userid_check = auth[2]

        if configuration.conversation_cache_configuration.type is None:
            logger.warning("Conversation cache is not configured")
            response = InternalServerErrorResponse.cache_unavailable()
            raise HTTPException(**response.model_dump())

        check_conversation_existence(user_id, conversation_id)

        # Update the topic summary in the cache, redacting any shell history
        configuration.conversation_cache.set_topic_summary(
            user_id,
            conversation_id,
            redact_shell_history(update_request.topic_summary),
            skip_userid_check,
        )

        logger.info(
            "Successfully updated topic summary for conversation %s for user %s",
            conversation_id,
            user_id,
        )

        span.set_attribute("conversations.updated", True)
        return ConversationUpdateResponse(
            conversation_id=conversation_id,
            success=True,
        )


def check_valid_conversation_id(conversation_id: str) -> None:
    """Check validity of conversation ID format."""
    if not check_suid(conversation_id):
        logger.error("Invalid conversation ID format: %s", conversation_id)
        response = BadRequestResponse(
            resource="conversation", resource_id=conversation_id
        )
        raise HTTPException(**response.model_dump())


def check_conversation_existence(user_id: str, conversation_id: str) -> None:
    """Check if conversation exists."""
    # checked already, but we need to make pyright happy
    if configuration.conversation_cache_configuration.type is None:
        return
    conversations = configuration.conversation_cache.list(user_id, False)
    conversation_ids = [conv.conversation_id for conv in conversations]
    if conversation_id not in conversation_ids:
        logger.error("No conversation found for conversation ID %s", conversation_id)
        response = NotFoundResponse(
            resource="conversation", resource_id=conversation_id
        )
        raise HTTPException(**response.model_dump())


def build_conversation_turn_from_cache_entry(entry: CacheEntry) -> ConversationTurn:
    """Build a ConversationTurn object from a cache entry.

    Each CacheEntry represents a single conversation turn with user query,
    assistant response, and optional tool calls/results.

    Args:
        entry: Cache entry representing one turn in the conversation

    Returns:
        ConversationTurn object with messages, tool_calls, tool_results, and timestamps

    """
    # Create Message objects for user and assistant
    messages = [
        Message(content=entry.query, type="user", referenced_documents=None),
        Message(
            content=entry.response,
            type="assistant",
            referenced_documents=entry.referenced_documents or None,
        ),
    ]

    # Extract tool calls and results (default to empty lists if None)
    tool_calls = entry.tool_calls or []
    tool_results = entry.tool_results or []

    return ConversationTurn(
        messages=messages,
        tool_calls=tool_calls,
        tool_results=tool_results,
        provider=entry.provider,
        model=entry.model,
        started_at=entry.started_at,
        completed_at=entry.completed_at,
    )
