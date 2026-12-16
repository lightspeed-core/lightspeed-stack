"""Tests for domain HTTP exception mappings."""

import pytest

from app.exceptions.mappings.conversations import CONVERSATION_HTTP_MAPPINGS
from app.exceptions.mappings.inference import INFERENCE_HTTP_MAPPINGS
from app.exceptions.mappings.prompts import PROMPT_HTTP_MAPPINGS
from conversations.display_history.errors import (
    ConversationAccessDeniedError,
    ConversationHistoryDatabaseError,
    ConversationHistoryError,
    ConversationNotFoundError,
    InvalidConversationIdError,
    TurnNotFoundError,
)
from models.api.responses.error import (
    BadRequestResponse,
    ForbiddenResponse,
    InternalServerErrorResponse,
    NotFoundResponse,
    UnprocessableEntityResponse,
)
from models.api.responses.error.bases import AbstractErrorResponse
from prompts.exceptions import (
    InvalidPromptIdError,
    PromptError,
    PromptNotFoundError,
    PromptRenderError,
    PromptValidationError,
    PromptVersionNotFoundError,
)
from providers.inference.errors import (
    InferenceError,
    ModelNotAvailableError,
    ModelTypeNotSupportedError,
    NoModelConfiguredError,
    ProviderNotFoundError,
)
from tests.unit.app.exceptions.helpers import (
    CONVERSATION_ID,
    PROMPT_ID,
    RESPONSE_ID,
    USER_ID,
    UnmappedConversationHistoryError,
    UnmappedInferenceError,
    UnmappedPromptError,
    http_request,
)


class _DerivedNotFound(ConversationNotFoundError):
    """Test-only subclass of a mapped exception."""


@pytest.mark.parametrize(
    ("exc", "expected", "method"),
    [
        (
            ConversationNotFoundError(CONVERSATION_ID),
            NotFoundResponse(resource="conversation", resource_id=CONVERSATION_ID),
            "GET",
        ),
        (
            TurnNotFoundError(RESPONSE_ID),
            NotFoundResponse(resource="response", resource_id=RESPONSE_ID),
            "GET",
        ),
        (
            InvalidConversationIdError("invalid-id"),
            BadRequestResponse(resource="conversation", resource_id="invalid-id"),
            "GET",
        ),
        (
            ConversationHistoryDatabaseError("list conversations"),
            InternalServerErrorResponse.database_error_for_operation(
                "list conversations"
            ),
            "GET",
        ),
    ],
    ids=[
        "conversation_not_found",
        "turn_not_found",
        "invalid_conversation_id",
        "database_error",
    ],
)
def test_mapping_matches_api_contract(
    exc: ConversationHistoryError,
    expected: AbstractErrorResponse,
    method: str,
) -> None:
    """Each mapped exception rebuilds the matching OpenAPI error model."""
    actual = CONVERSATION_HTTP_MAPPINGS[type(exc)](http_request(method), exc)
    assert actual.model_dump() == expected.model_dump()


@pytest.mark.parametrize(
    ("method", "action"),
    [
        ("GET", "read"),
        ("DELETE", "delete"),
        ("PUT", "update"),
        ("PATCH", "update"),
        ("POST", "access"),
    ],
)
def test_access_denied_uses_http_method_as_action(method: str, action: str) -> None:
    """Forbidden bodies take the action from the request method."""
    exc = ConversationAccessDeniedError(CONVERSATION_ID, USER_ID)
    expected = ForbiddenResponse.conversation(
        action=action,
        resource_id=CONVERSATION_ID,
        user_id=USER_ID,
    )
    actual = CONVERSATION_HTTP_MAPPINGS[type(exc)](http_request(method), exc)
    assert actual.model_dump() == expected.model_dump()


@pytest.mark.parametrize(
    "exc_type",
    [
        ConversationHistoryError,
        UnmappedConversationHistoryError,
        _DerivedNotFound,
    ],
    ids=["base", "unmapped_subclass", "mapped_parent_subclass"],
)
def test_exact_type_lookup_skips_unmapped_types(
    exc_type: type[ConversationHistoryError],
) -> None:
    """Only concrete mapped types are dict keys; subclasses do not inherit entries."""
    assert exc_type not in CONVERSATION_HTTP_MAPPINGS


class _DerivedPromptNotFound(PromptNotFoundError):
    """Test-only subclass of a mapped prompt exception."""


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (
            PromptNotFoundError(PROMPT_ID),
            NotFoundResponse(resource="prompt", resource_id=PROMPT_ID),
        ),
        (
            PromptVersionNotFoundError(PROMPT_ID, 9),
            NotFoundResponse.prompt_version(prompt_id=PROMPT_ID, version=9),
        ),
        (
            InvalidPromptIdError("not_a_prompt_id"),
            BadRequestResponse(resource="prompt", resource_id="not_a_prompt_id"),
        ),
        (
            PromptValidationError("The template must not be empty"),
            UnprocessableEntityResponse(
                response="Invalid attribute value",
                cause="The template must not be empty",
            ),
        ),
        (
            PromptRenderError("Missing variables: {'age'}"),
            UnprocessableEntityResponse(
                response="Invalid attribute value",
                cause="Missing variables: {'age'}",
            ),
        ),
    ],
    ids=[
        "prompt_not_found",
        "prompt_version_not_found",
        "invalid_prompt_id",
        "prompt_validation",
        "prompt_render",
    ],
)
def test_prompt_mapping_matches_api_contract(
    exc: PromptError,
    expected: AbstractErrorResponse,
) -> None:
    """Each mapped prompt exception rebuilds the matching OpenAPI error model."""
    actual = PROMPT_HTTP_MAPPINGS[type(exc)](http_request(), exc)
    assert actual.model_dump() == expected.model_dump()


@pytest.mark.parametrize(
    "exc_type",
    [
        PromptError,
        UnmappedPromptError,
        _DerivedPromptNotFound,
    ],
    ids=["base", "unmapped_subclass", "mapped_parent_subclass"],
)
def test_prompt_exact_type_lookup_skips_unmapped_types(
    exc_type: type[PromptError],
) -> None:
    """Only concrete mapped types are dict keys; subclasses do not inherit entries."""
    assert exc_type not in PROMPT_HTTP_MAPPINGS


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (
            ProviderNotFoundError("openai"),
            NotFoundResponse(resource="provider", resource_id="openai"),
        ),
        (
            ModelNotAvailableError("granite", "llm", "watsonx"),
            NotFoundResponse(resource="model", resource_id="granite"),
        ),
        (
            NoModelConfiguredError("llm"),
            NotFoundResponse(resource="model", resource_id=None),
        ),
        (
            ModelTypeNotSupportedError("rerank", "openai"),
            UnprocessableEntityResponse(
                response="Model type not supported",
                cause="Model type 'rerank' is not supported by provider 'openai'",
            ),
        ),
    ],
    ids=[
        "provider_not_found",
        "model_not_available",
        "no_model_configured",
        "model_type_not_supported",
    ],
)
def test_inference_mapping_matches_api_contract(
    exc: InferenceError,
    expected: AbstractErrorResponse,
) -> None:
    """Each mapped inference exception rebuilds the matching OpenAPI error model."""
    actual = INFERENCE_HTTP_MAPPINGS[type(exc)](http_request(), exc)
    assert actual.model_dump() == expected.model_dump()


@pytest.mark.parametrize(
    "exc_type",
    [
        InferenceError,
        UnmappedInferenceError,
    ],
    ids=["base", "unmapped_subclass"],
)
def test_inference_exact_type_lookup_skips_unmapped_types(
    exc_type: type[InferenceError],
) -> None:
    """Only concrete mapped types are dict keys; subclasses do not inherit entries."""
    assert exc_type not in INFERENCE_HTTP_MAPPINGS
