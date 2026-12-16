"""Tests for application exception handler registration and serialization."""

import json

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from app.exceptions.handlers import register_application_exception_handlers
from app.exceptions.mappings import (
    conversation_exception_handler,
    inference_exception_handler,
    prompt_exception_handler,
)
from conversations.display_history.errors import (
    ConversationHistoryError,
    ConversationNotFoundError,
)
from models.api.responses.error import (
    InternalServerErrorResponse,
    NotFoundResponse,
)
from models.api.responses.error.bases import AbstractErrorResponse
from prompts.exceptions import PromptError, PromptNotFoundError
from providers.inference.errors import InferenceError, ProviderNotFoundError
from tests.unit.app.exceptions.helpers import (
    CONVERSATION_ID,
    PROMPT_ID,
    UnmappedConversationHistoryError,
    UnmappedInferenceError,
    UnmappedPromptError,
    http_request,
)


def _assert_matches_http_exception(
    response: JSONResponse, error: AbstractErrorResponse
) -> None:
    """JSON body matches FastAPI HTTPException(**error.model_dump())."""
    http_exc = HTTPException(**error.model_dump())
    assert response.status_code == http_exc.status_code
    assert json.loads(bytes(response.body)) == {"detail": http_exc.detail}


def test_register_application_exception_handlers() -> None:
    """Domain errors are handled through each module's base class."""
    app = FastAPI()
    register_application_exception_handlers(app)
    assert (
        app.exception_handlers[ConversationHistoryError]
        is conversation_exception_handler
    )
    assert app.exception_handlers[PromptError] is prompt_exception_handler
    assert app.exception_handlers[InferenceError] is inference_exception_handler


def test_handler_serializes_mapped_error_like_http_exception() -> None:
    """Mapped errors become JSON with the same detail envelope as HTTPException."""
    response = conversation_exception_handler(
        http_request(),
        ConversationNotFoundError(CONVERSATION_ID),
    )
    _assert_matches_http_exception(
        response,
        NotFoundResponse(resource="conversation", resource_id=CONVERSATION_ID),
    )


def test_unmapped_error_is_sanitized() -> None:
    """Unmapped domain errors return a generic 500 without internal details."""
    response = conversation_exception_handler(
        http_request(),
        UnmappedConversationHistoryError(),
    )
    assert b"secret-internal-detail" not in response.body
    _assert_matches_http_exception(response, InternalServerErrorResponse.generic())


def test_prompt_handler_serializes_mapped_error_like_http_exception() -> None:
    """Mapped prompt errors become JSON with the same detail envelope as HTTPException."""
    response = prompt_exception_handler(
        http_request(),
        PromptNotFoundError(PROMPT_ID),
    )
    _assert_matches_http_exception(
        response,
        NotFoundResponse(resource="prompt", resource_id=PROMPT_ID),
    )


def test_inference_handler_serializes_mapped_error_like_http_exception() -> None:
    """Mapped inference errors become JSON with the same detail envelope as HTTPException."""
    provider_id = "missing-provider"
    response = inference_exception_handler(
        http_request(),
        ProviderNotFoundError(provider_id),
    )
    _assert_matches_http_exception(
        response,
        NotFoundResponse(resource="provider", resource_id=provider_id),
    )


def test_unmapped_inference_error_is_sanitized() -> None:
    """Unmapped inference domain errors return a generic 500 without internal details."""
    response = inference_exception_handler(
        http_request(),
        UnmappedInferenceError(),
    )
    assert b"secret-internal-detail" not in response.body
    _assert_matches_http_exception(response, InternalServerErrorResponse.generic())


def test_unmapped_prompt_error_is_sanitized() -> None:
    """Unmapped prompt domain errors return a generic 500 without internal details."""
    response = prompt_exception_handler(
        http_request(),
        UnmappedPromptError(),
    )
    assert b"secret-internal-detail" not in response.body
    _assert_matches_http_exception(response, InternalServerErrorResponse.generic())
