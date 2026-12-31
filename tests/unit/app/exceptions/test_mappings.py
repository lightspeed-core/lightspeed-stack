"""Tests for domain HTTP exception mappings."""

import pytest

from agent.types.errors.mcp import (
    MCPAuthError,
    MCPConnectionError,
    MCPDuplicateError,
    MCPError,
    MCPHealthError,
)
from agent.types.errors.output import AgentOutputError, InvalidTextFormatError
from agui.errors import (
    AGUIError,
    RunIdConflictError,
    RunThreadMismatchError,
    ServerModeUnavailableError,
    UnknownToolCallError,
)
from app.exceptions.mappings.agent_output import AGENT_OUTPUT_HTTP_MAPPINGS
from app.exceptions.mappings.agui import AGUI_HTTP_MAPPINGS
from app.exceptions.mappings.conversations import CONVERSATION_HTTP_MAPPINGS
from app.exceptions.mappings.inference import INFERENCE_HTTP_MAPPINGS
from app.exceptions.mappings.knowledge import KNOWLEDGE_HTTP_MAPPINGS
from app.exceptions.mappings.mcp import MCP_HTTP_MAPPINGS
from app.exceptions.mappings.prompts import PROMPT_HTTP_MAPPINGS
from conversations.display_history.errors import (
    ConversationAccessDeniedError,
    ConversationHistoryDatabaseError,
    ConversationHistoryError,
    ConversationNotFoundError,
    InvalidConversationIdError,
    TurnNotFoundError,
)
from knowledge.errors import KnowledgeError, KnowledgeSourceNotFoundError
from models.api.responses.error import (
    BadRequestResponse,
    ConflictResponse,
    ForbiddenResponse,
    InternalServerErrorResponse,
    NotFoundResponse,
    ServiceUnavailableResponse,
    UnauthorizedResponse,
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
    UnmappedAgentOutputError,
    UnmappedAGUIError,
    UnmappedConversationHistoryError,
    UnmappedInferenceError,
    UnmappedKnowledgeError,
    UnmappedMCPError,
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
        ("POST", "read"),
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


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (
            KnowledgeSourceNotFoundError("docs-rag"),
            NotFoundResponse(resource="rag", resource_id="docs-rag"),
        ),
    ],
    ids=["knowledge_source_not_found"],
)
def test_knowledge_mapping_matches_api_contract(
    exc: KnowledgeError,
    expected: AbstractErrorResponse,
) -> None:
    """Each mapped knowledge exception rebuilds the matching OpenAPI error model."""
    actual = KNOWLEDGE_HTTP_MAPPINGS[type(exc)](http_request(), exc)
    assert actual.model_dump() == expected.model_dump()


@pytest.mark.parametrize(
    "exc_type",
    [KnowledgeError, UnmappedKnowledgeError],
    ids=["base", "unmapped_subclass"],
)
def test_knowledge_exact_type_lookup_skips_unmapped_types(
    exc_type: type[KnowledgeError],
) -> None:
    """Only concrete mapped types are dict keys; subclasses do not inherit entries."""
    assert exc_type not in KNOWLEDGE_HTTP_MAPPINGS


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (
            MCPAuthError("docs", "https://mcp.example/sse", "HTTP 401"),
            UnauthorizedResponse(
                cause="MCP server at https://mcp.example/sse requires authentication"
            ),
        ),
        (
            MCPConnectionError("docs", "https://mcp.example/sse", "connection refused"),
            ServiceUnavailableResponse(
                backend_name="MCP server 'docs'",
                cause="connection refused",
            ),
        ),
        (
            MCPHealthError(
                "docs", "https://mcp.example/sse", "Server info not available"
            ),
            ServiceUnavailableResponse(
                backend_name="MCP server 'docs'",
                cause="Server info not available",
            ),
        ),
        (
            MCPDuplicateError(
                "docs", "https://mcp.example/sse", "Duplicate MCP server id"
            ),
            ConflictResponse(resource="mcp server", resource_id="docs"),
        ),
    ],
    ids=[
        "mcp_auth",
        "mcp_connection",
        "mcp_health",
        "mcp_duplicate",
    ],
)
def test_mcp_mapping_matches_api_contract(
    exc: MCPError,
    expected: AbstractErrorResponse,
) -> None:
    """Each mapped MCP exception rebuilds the matching OpenAPI error model."""
    actual = MCP_HTTP_MAPPINGS[type(exc)](http_request(), exc)
    assert actual.model_dump() == expected.model_dump()


@pytest.mark.parametrize(
    "exc_type",
    [MCPError, UnmappedMCPError],
    ids=["base", "unmapped_subclass"],
)
def test_mcp_exact_type_lookup_skips_unmapped_types(
    exc_type: type[MCPError],
) -> None:
    """Only concrete mapped types are dict keys; subclasses do not inherit entries."""
    assert exc_type not in MCP_HTTP_MAPPINGS


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (
            InvalidTextFormatError("json_schema requires a name"),
            UnprocessableEntityResponse(
                response="Invalid text.format",
                cause="json_schema requires a name",
            ),
        ),
    ],
    ids=["invalid_text_format"],
)
def test_agent_output_mapping_matches_api_contract(
    exc: AgentOutputError,
    expected: AbstractErrorResponse,
) -> None:
    """Each mapped agent output exception rebuilds the matching OpenAPI error model."""
    actual = AGENT_OUTPUT_HTTP_MAPPINGS[type(exc)](http_request(), exc)
    assert actual.model_dump() == expected.model_dump()


@pytest.mark.parametrize(
    "exc_type",
    [AgentOutputError, UnmappedAgentOutputError],
    ids=["base", "unmapped_subclass"],
)
def test_agent_output_exact_type_lookup_skips_unmapped_types(
    exc_type: type[AgentOutputError],
) -> None:
    """Only concrete mapped types are dict keys; subclasses do not inherit entries."""
    assert exc_type not in AGENT_OUTPUT_HTTP_MAPPINGS


AGUI_THREAD_ID = "123e4567-e89b-12d3-a456-426614174000"
AGUI_RUN_THREAD_MISMATCH = RunThreadMismatchError(
    AGUI_THREAD_ID, RESPONSE_ID, "parent is not the tip"
)


@pytest.mark.parametrize(
    ("exc", "expected", "status_code"),
    [
        (
            ServerModeUnavailableError(),
            UnprocessableEntityResponse.server_mode_unavailable(),
            422,
        ),
        (RunIdConflictError(RESPONSE_ID), ConflictResponse.run_id(RESPONSE_ID), 409),
        (
            AGUI_RUN_THREAD_MISMATCH,
            ConflictResponse.run_thread(str(AGUI_RUN_THREAD_MISMATCH)),
            409,
        ),
        (
            UnknownToolCallError(["call_1", "call_2"]),
            UnprocessableEntityResponse.unknown_tool_call(["call_1", "call_2"]),
            422,
        ),
    ],
    ids=[
        "server_mode_unavailable",
        "run_id_conflict",
        "run_thread_mismatch",
        "unknown_tool_call",
    ],
)
def test_agui_mapping_matches_api_contract(
    exc: AGUIError, expected: AbstractErrorResponse, status_code: int
) -> None:
    """Each mapped AG-UI exception rebuilds the matching OpenAPI error model."""
    actual = AGUI_HTTP_MAPPINGS[type(exc)](http_request("POST"), exc)
    assert actual.model_dump() == expected.model_dump()
    assert actual.status_code == status_code


@pytest.mark.parametrize(
    "exc_type",
    [AGUIError, UnmappedAGUIError],
    ids=["base", "unmapped_subclass"],
)
def test_agui_exact_type_lookup_skips_unmapped_types(
    exc_type: type[AGUIError],
) -> None:
    """Only concrete mapped types are dict keys; subclasses do not inherit entries."""
    assert exc_type not in AGUI_HTTP_MAPPINGS
