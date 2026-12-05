# pylint: disable=unsupported-membership-test,unsubscriptable-object,too-many-lines

"""Unit tests for all successful response models."""

from datetime import UTC, datetime

import pytest
from ag_ui.core import Event, EventType
from pydantic import AnyHttpUrl, AnyUrl, ConfigDict, TypeAdapter, ValidationError
from pydantic_core import SchemaError

from conversations.display_history.agentic.models.conversation import (
    ConversationMetadata,
)
from models.api.responses.successful import (
    AgenticConversationGetResponse,
    AgenticConversationListResponse,
    AGUIResponse,
    AuthorizedResponse,
    ConfigurationResponse,
    ConversationDeleteResponse,
    ConversationResponse,
    ConversationsListResponse,
    ConversationsListResponseV2,
    ConversationUpdateResponse,
    FeedbackResponse,
    FeedbackStatusUpdateResponse,
    InfoResponse,
    LivenessResponse,
    MCPClientAuthOptionsResponse,
    ModelsResponse,
    QueryResponse,
    RAGInfoResponse,
    RAGListResponse,
    ReadinessResponse,
    ShieldsResponse,
    StatusResponse,
    StreamingQueryResponse,
    ToolsResponse,
)
from models.api.responses.successful.bases import AbstractSuccessfulResponse
from models.common import (
    ConversationDetails,
    ConversationListItemV2,
    HealthStatus,
    MCPServerAuthInfo,
    ProviderHealthStatus,
)
from models.common.turn_summary import (
    ReferencedDocument,
    ToolCallSummary,
    ToolResultSummary,
)
from models.config import (
    Configuration,
    OgxConfiguration,
    ServiceConfiguration,
    UserDataCollection,
)


class TestModelsResponse:
    """Test cases for ModelsResponse."""

    def test_constructor(self) -> None:
        """Test ModelsResponse with valid models list."""
        models = [
            {
                "identifier": "openai/gpt-4-turbo",
                "metadata": {},
                "api_model_type": "llm",
                "provider_id": "openai",
                "type": "model",
                "provider_resource_id": "gpt-4-turbo",
                "model_type": "llm",
            }
        ]
        response = ModelsResponse(models=models)
        assert isinstance(response, AbstractSuccessfulResponse)
        assert [model.model_dump() for model in response.models] == models
        assert len(response.models) == 1

    def test_empty_models_list(self) -> None:
        """Test ModelsResponse with empty models list."""
        response = ModelsResponse(models=[])
        assert response.models == []
        assert len(response.models) == 0

    def test_multiple_models(self) -> None:
        """Test ModelsResponse with multiple models."""
        models = [
            {
                "identifier": "model1",
                "provider_id": "provider1",
                "api_model_type": "llm",
                "model_type": "llm",
            },
            {
                "identifier": "model2",
                "provider_id": "provider2",
                "api_model_type": "embedding",
                "model_type": "embedding",
            },
        ]
        response = ModelsResponse(models=models)
        assert len(response.models) == 2

    def test_missing_required_parameter(self) -> None:
        """Test ModelsResponse raises ValidationError when models is missing."""
        with pytest.raises(ValidationError):
            ModelsResponse()  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test ModelsResponse.openapi_response() method.

        Verify ModelsResponse.openapi_response() produces a well-formed OpenAPI
        response with a JSON example.

        Asserts that the returned mapping has description "Successful
        response", uses ModelsResponse as the model, includes an
        'application/json' content entry with an 'example' containing a
        'models' list, and that the number of examples in the model JSON schema
        equals 1.
        """
        schema = ModelsResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = ModelsResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == ModelsResponse
        assert "content" in result
        assert "application/json" in result["content"]

        # For single-example responses, check "example" key exists
        assert "example" in result["content"]["application/json"]
        example = result["content"]["application/json"]["example"]
        assert "models" in example
        assert isinstance(example["models"], list)

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestToolsResponse:
    """Test cases for ToolsResponse."""

    def test_constructor(self) -> None:
        """Test ToolsResponse with valid tools list."""
        tools = [
            {
                "identifier": "filesystem_read",
                "description": "Read contents of a file",
                "parameters": [],
                "provider_id": "model-context-protocol",
                "toolgroup_id": "filesystem-tools",
                "server_source": "http://localhost:3000",
                "type": "tool",
            }
        ]
        response = ToolsResponse(tools=tools)
        assert isinstance(response, AbstractSuccessfulResponse)
        assert [tool.model_dump() for tool in response.tools] == tools

    def test_empty_tools_list(self) -> None:
        """Test ToolsResponse with empty tools list."""
        response = ToolsResponse(tools=[])
        assert response.tools == []

    def test_missing_required_parameter(self) -> None:
        """Test ToolsResponse raises ValidationError when tools is missing."""
        with pytest.raises(ValidationError):
            ToolsResponse()  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test ToolsResponse.openapi_response() method."""
        schema = ToolsResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = ToolsResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == ToolsResponse
        assert "example" in result["content"]["application/json"]
        assert "tools" in result["content"]["application/json"]["example"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestShieldsResponse:
    """Test cases for ShieldsResponse."""

    def test_constructor(self) -> None:
        """Test ShieldsResponse with valid shields list."""
        shields = [
            {
                "name": "question-validity",
                "provider_id": "question_validity",
                "type": "shield",
                "config": {
                    "model_id": "openai/gpt-5.6-luna",
                    "model_prompt": "Is this question valid?",
                    "invalid_question_response": (
                        "I can only answer questions about the product."
                    ),
                },
            }
        ]
        response = ShieldsResponse(shields=shields)
        assert isinstance(response, AbstractSuccessfulResponse)
        assert [shield.model_dump() for shield in response.shields] == shields

    def test_missing_required_parameter(self) -> None:
        """Test ShieldsResponse raises ValidationError when shields is missing."""
        with pytest.raises(ValidationError):
            ShieldsResponse()  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test ShieldsResponse.openapi_response() method."""
        schema = ShieldsResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = ShieldsResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == ShieldsResponse
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestQueryResponse:
    """Test cases for QueryResponse."""

    def test_constructor_minimal(self) -> None:
        """Test QueryResponse with only required fields."""
        response_obj = QueryResponse(
            response="Test response"
        )  # pyright: ignore[reportCallIssue]
        assert isinstance(response_obj, AbstractSuccessfulResponse)
        assert response_obj.response == "Test response"
        assert response_obj.conversation_id is None
        assert response_obj.tool_calls == []
        assert response_obj.tool_results == []
        assert response_obj.referenced_documents == []
        assert response_obj.truncated is False
        assert response_obj.input_tokens == 0
        assert response_obj.output_tokens == 0
        assert response_obj.available_quotas == {}

    def test_constructor_full(self) -> None:
        """Test QueryResponse with all fields."""
        tool_calls = [
            ToolCallSummary(
                id="call-1", name="tool1", args={"arg": "value"}, type="tool_call"
            )
        ]
        tool_results = [
            ToolResultSummary(
                id="call-1",
                status="success",
                content='{"chunks_found": 5}',
                type="tool_result",
                round=1,
            )
        ]
        referenced_docs = [
            ReferencedDocument(
                doc_url=AnyUrl("https://example.com"),
                doc_title="Doc",
                document_id="test_doc_1",
            )
        ]

        response = QueryResponse(  # pyright: ignore[reportCallIssue]
            conversation_id="conv-123",
            response="Test response",
            tool_calls=tool_calls,
            tool_results=tool_results,
            referenced_documents=referenced_docs,
            truncated=True,
            input_tokens=100,
            output_tokens=50,
            available_quotas={"daily": 1000},
        )
        assert response.conversation_id == "conv-123"
        assert response.tool_calls == tool_calls
        assert response.referenced_documents == referenced_docs
        assert response.truncated is True
        assert response.input_tokens == 100
        assert response.output_tokens == 50
        assert response.available_quotas == {"daily": 1000}

    def test_missing_required_parameter(self) -> None:
        """Test QueryResponse raises ValidationError when response is missing."""
        with pytest.raises(ValidationError):
            QueryResponse()  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test QueryResponse.openapi_response() method."""
        schema = QueryResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = QueryResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == QueryResponse
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestInfoResponse:
    """Test cases for InfoResponse."""

    def test_constructor(self) -> None:
        """Test InfoResponse with all fields."""
        response = InfoResponse(
            name="Lightspeed Stack",
            service_version="1.0.0",
        )
        assert isinstance(response, AbstractSuccessfulResponse)
        assert response.name == "Lightspeed Stack"
        assert response.service_version == "1.0.0"

    def test_missing_required_parameters(self) -> None:
        """Test InfoResponse raises ValidationError when required fields are missing."""
        with pytest.raises(ValidationError):
            InfoResponse()  # pyright: ignore[reportCallIssue]
        with pytest.raises(ValidationError):
            InfoResponse(name="Test")  # pyright: ignore[reportCallIssue]

    def test_exposes_only_lcore_identity(self) -> None:
        """Test InfoResponse fields and example carry only the LCORE identity."""
        expected_fields = {"name", "service_version"}
        assert set(InfoResponse.model_fields) == expected_fields
        assert set(InfoResponse.model_json_schema()["examples"][0]) == expected_fields

    def test_openapi_response(self) -> None:
        """Test InfoResponse.openapi_response() method."""
        schema = InfoResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = InfoResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == InfoResponse
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestReadinessResponse:
    """Test cases for ReadinessResponse."""

    def test_constructor_ready(self) -> None:
        """Test ReadinessResponse when service is ready."""
        response = ReadinessResponse(
            ready=True,
            reason="Service is ready",
            overall_status=HealthStatus.HEALTHY,
            providers=[],
        )
        assert isinstance(response, AbstractSuccessfulResponse)
        assert response.ready is True
        assert response.reason == "Service is ready"
        assert response.overall_status == HealthStatus.HEALTHY
        assert response.providers == []

    def test_constructor_not_ready(self) -> None:
        """Test ReadinessResponse when service is not ready."""
        providers = [
            ProviderHealthStatus(
                provider_id="provider1", status="unhealthy", message="Error"
            )
        ]
        response = ReadinessResponse(
            ready=False,
            reason="Service is not ready",
            overall_status=HealthStatus.UNHEALTHY,
            providers=providers,
        )
        assert response.ready is False
        assert response.overall_status == HealthStatus.UNHEALTHY
        assert len(response.providers) == 1
        assert response.providers[0].provider_id == "provider1"

    def test_missing_required_parameters(self) -> None:
        """Test ReadinessResponse raises ValidationError when required fields are missing."""
        with pytest.raises(ValidationError):
            ReadinessResponse()  # pyright: ignore[reportCallIssue]
        with pytest.raises(ValidationError):
            ReadinessResponse(ready=True)  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test ReadinessResponse.openapi_response() method.

        Verify ReadinessResponse.openapi_response() returns the expected
        OpenAPI structure and examples.

        Asserts the returned mapping has description "Successful response", the
        `model` is ReadinessResponse, and `content["application/json"]`
        contains an "example". Also verifies the number of examples in
        ReadinessResponse.model_json_schema() equals 1 (healthy).
        """
        schema = ReadinessResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = ReadinessResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == ReadinessResponse
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestLivenessResponse:
    """Test cases for LivenessResponse."""

    def test_constructor_alive(self) -> None:
        """Test LivenessResponse when service is alive."""
        response = LivenessResponse(alive=True)
        assert isinstance(response, AbstractSuccessfulResponse)
        assert response.alive is True

    def test_constructor_not_alive(self) -> None:
        """Test LivenessResponse when service is not alive."""
        response = LivenessResponse(alive=False)
        assert response.alive is False

    def test_missing_required_parameter(self) -> None:
        """Test LivenessResponse raises ValidationError when alive is missing."""
        with pytest.raises(ValidationError):
            LivenessResponse()  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test LivenessResponse.openapi_response() method."""
        schema = LivenessResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = LivenessResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == LivenessResponse
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestFeedbackResponse:
    """Test cases for FeedbackResponse."""

    def test_constructor(self) -> None:
        """Test FeedbackResponse with response message."""
        response = FeedbackResponse(response="feedback received")
        assert isinstance(response, AbstractSuccessfulResponse)
        assert response.response == "feedback received"

    def test_missing_required_parameter(self) -> None:
        """Test FeedbackResponse raises ValidationError when response is missing."""
        with pytest.raises(ValidationError):
            FeedbackResponse()  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test FeedbackResponse.openapi_response() method.

        Verify FeedbackResponse.openapi_response() produces a valid OpenAPI
        response with an example.

        Asserts that the returned mapping has description "Successful
        response", uses FeedbackResponse as the model, contains an
        "application/json" content entry with an "example", and that the
        model's JSON schema exposes exactly one example.
        """
        schema = FeedbackResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = FeedbackResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == FeedbackResponse
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestStatusResponse:
    """Test cases for StatusResponse."""

    def test_constructor_feedback_enabled(self) -> None:
        """Test the StatusResponse constructor."""
        sr = StatusResponse(functionality="feedback", status={"enabled": True})
        assert sr.functionality == "feedback"
        assert sr.status == {"enabled": True}
        assert isinstance(sr, AbstractSuccessfulResponse)

    def test_constructor_feedback_disabled(self) -> None:
        """Test the StatusResponse constructor.

        Verifies that StatusResponse stores a disabled feedback status and is
        an AbstractSuccessfulResponse.

        Asserts that `functionality` is "feedback", `status` equals {"enabled":
        False}, and the instance is a subclass of AbstractSuccessfulResponse.
        """
        sr = StatusResponse(functionality="feedback", status={"enabled": False})
        assert sr.functionality == "feedback"
        assert sr.status == {"enabled": False}
        assert isinstance(sr, AbstractSuccessfulResponse)

    def test_missing_required_parameters(self) -> None:
        """Test StatusResponse raises ValidationError when required fields are missing."""
        with pytest.raises(ValidationError):
            StatusResponse()  # pyright: ignore[reportCallIssue]
        with pytest.raises(ValidationError):
            StatusResponse(functionality="feedback")  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test StatusResponse.openapi_response() method.

        Verify StatusResponse.openapi_response() returns a valid OpenAPI
        response with an example consistent with the model schema.

        Asserts that the returned mapping:
        - has description "Successful response"
        - sets the model to StatusResponse
        - contains an "application/json" content entry with an "example"
        Also asserts the model JSON schema defines exactly one example.
        """
        schema = StatusResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = StatusResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == StatusResponse
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestAuthorizedResponse:
    """Test cases for AuthorizedResponse."""

    def test_constructor(self) -> None:
        """Test AuthorizedResponse with all fields."""
        response = AuthorizedResponse(
            user_id="123e4567-e89b-12d3-a456-426614174000",
            username="user1",
            skip_userid_check=False,
        )
        assert isinstance(response, AbstractSuccessfulResponse)
        assert response.user_id == "123e4567-e89b-12d3-a456-426614174000"
        assert response.username == "user1"
        assert response.skip_userid_check is False

    def test_skip_userid_check_true(self) -> None:
        """Test AuthorizedResponse with skip_userid_check=True.

        Verify that AuthorizedResponse records skip_userid_check when provided.
        """
        response = AuthorizedResponse(
            user_id="user-123", username="test", skip_userid_check=True
        )
        assert response.skip_userid_check is True

    def test_missing_required_parameters(self) -> None:
        """Test AuthorizedResponse raises ValidationError when required fields are missing."""
        with pytest.raises(ValidationError):
            AuthorizedResponse()  # pyright: ignore[reportCallIssue]
        with pytest.raises(ValidationError):
            AuthorizedResponse(user_id="user-123")  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test AuthorizedResponse.openapi_response() method."""
        schema = AuthorizedResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = AuthorizedResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == AuthorizedResponse
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1

    def test_constructor_fields_required(self) -> None:
        """Test the AuthorizedResponse constructor.

        Verify AuthorizedResponse requires both user_id and username.

        Asserts that constructing AuthorizedResponse with no arguments, with
        only `username`, or with only `user_id` raises a
        pydantic.ValidationError.
        """
        with pytest.raises(ValidationError):
            # missing all parameters
            _ = AuthorizedResponse()  # pyright: ignore[reportCallIssue]

        with pytest.raises(ValidationError):
            # missing user_id parameter
            _ = AuthorizedResponse(
                username="testuser"
            )  # pyright: ignore[reportCallIssue]

        with pytest.raises(ValidationError):
            # missing username parameter
            _ = AuthorizedResponse(
                user_id="123e4567-e89b-12d3-a456-426614174000"
            )  # pyright: ignore[reportCallIssue]


class TestConversationResponse:
    """Test cases for ConversationResponse."""

    def test_constructor(self) -> None:
        """Test ConversationResponse with conversation_id and chat_history."""
        chat_history = [
            {
                "messages": [
                    {"content": "Hello", "type": "user"},
                    {"content": "Hi there!", "type": "assistant"},
                ],
                "tool_calls": [],
                "tool_results": [],
                "provider": "google",
                "model": "gemini-2.0-flash-exp",
                "started_at": "2024-01-01T00:01:00Z",
                "completed_at": "2024-01-01T00:01:05Z",
            }
        ]
        response = ConversationResponse(
            conversation_id="123e4567-e89b-12d3-a456-426614174000",
            chat_history=chat_history,  # pyright: ignore[reportArgumentType]
        )
        assert isinstance(response, AbstractSuccessfulResponse)
        assert response.conversation_id == "123e4567-e89b-12d3-a456-426614174000"
        # Convert ConversationTurn objects to dicts for comparison (exclude None for clean output)
        actual_history = [
            turn.model_dump(exclude_none=True) for turn in response.chat_history
        ]
        assert actual_history == chat_history

    def test_empty_chat_history(self) -> None:
        """Test ConversationResponse with empty chat_history."""
        response = ConversationResponse(conversation_id="conv-123", chat_history=[])
        assert response.chat_history == []

    def test_missing_required_parameters(self) -> None:
        """Test ConversationResponse raises ValidationError when required fields are missing."""
        with pytest.raises(ValidationError):
            ConversationResponse()  # pyright: ignore[reportCallIssue]
        with pytest.raises(ValidationError):
            ConversationResponse(
                conversation_id="conv-123"
            )  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test ConversationResponse.openapi_response() method."""
        schema = ConversationResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = ConversationResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == ConversationResponse
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestConversationDeleteResponse:
    """Test cases for ConversationDeleteResponse."""

    def test_constructor_deleted(self) -> None:
        """Test ConversationDeleteResponse when conversation is deleted."""
        response = ConversationDeleteResponse(
            deleted=True, conversation_id="123e4567-e89b-12d3-a456-426614174000"
        )
        assert isinstance(response, ConversationDeleteResponse)
        assert response.conversation_id == "123e4567-e89b-12d3-a456-426614174000"
        assert response.deleted is True
        assert response.model_dump()["response"] == "Conversation deleted successfully"

    def test_constructor_not_deleted(self) -> None:
        """Test ConversationDeleteResponse when conversation cannot be deleted."""
        response = ConversationDeleteResponse(deleted=False, conversation_id="conv-123")
        assert response.deleted is False
        assert response.model_dump()["response"] == "Conversation not found"

    def test_missing_required_parameters(self) -> None:
        """Test ConversationDeleteResponse raises ValidationError when required fields missing."""
        with pytest.raises(ValidationError):
            ConversationDeleteResponse()  # pylint: disable=missing-kwoa # pyright: ignore[reportCallIssue]
        with pytest.raises(ValidationError):
            ConversationDeleteResponse(  # pylint: disable=missing-kwoa # pyright: ignore[reportCallIssue]
                deleted=True
            )
        with pytest.raises(ValidationError):
            ConversationDeleteResponse(  # pylint: disable=missing-kwoa # pyright: ignore[reportCallIssue]
                conversation_id="conv-123"
            )

    def test_openapi_response(self) -> None:
        """Test ConversationDeleteResponse.openapi_response() method."""
        schema = ConversationDeleteResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = ConversationDeleteResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == ConversationDeleteResponse
        assert "examples" in result["content"]["application/json"]
        examples = result["content"]["application/json"]["examples"]

        # Verify example count matches schema examples count
        assert len(examples) == expected_count
        assert expected_count == 2

        # Verify all labeled examples are present
        assert "deleted" in examples
        assert "not found" in examples

        # Verify example structure for "deleted" example
        deleted_example = examples["deleted"]
        assert "value" in deleted_example
        assert (
            deleted_example["value"]["conversation_id"]
            == "123e4567-e89b-12d3-a456-426614174000"
        )
        assert deleted_example["value"]["deleted"] is True
        assert (
            deleted_example["value"]["response"] == "Conversation deleted successfully"
        )

        # Verify example structure for "not found" example
        not_found_example = examples["not found"]
        assert "value" in not_found_example
        assert not_found_example["value"]["conversation_id"] == (
            "123e4567-e89b-12d3-a456-426614174000"
        )
        assert not_found_example["value"]["deleted"] is False
        assert not_found_example["value"]["response"] == "Conversation not found"

    def test_openapi_response_missing_label(self) -> None:
        """Test openapi_response() raises SchemaError when example has no label.

        Verifies that calling openapi_response() on a response model whose JSON
        schema examples lack a required "label" raises a SchemaError.

        Creates a ConversationDeleteResponse subclass with a malformed
        json_schema_extra.examples entry missing the "label" key and asserts
        openapi_response() fails with an error message containing "has no
        label".
        """

        class InvalidResponse(ConversationDeleteResponse):
            """Class with invalid examples (missing label)."""

            model_config = {
                "json_schema_extra": {
                    "examples": [
                        {
                            # Missing "label" key
                            "value": {
                                "conversation_id": "123e4567-e89b-12d3-a456-426614174000",
                                "success": True,
                                "response": "Conversation deleted successfully",
                            },
                        },
                    ]
                }
            }

        with pytest.raises(SchemaError, match="has no label"):
            InvalidResponse.openapi_response()

    def test_openapi_response_missing_value(self) -> None:
        """Test openapi_response() raises SchemaError when example has no value."""

        class InvalidResponse(ConversationDeleteResponse):
            """Class with invalid examples (missing value)."""

            model_config = {
                "json_schema_extra": {
                    "examples": [
                        {
                            "label": "deleted",
                            # Missing "value" key
                        },
                    ]
                }
            }

        with pytest.raises(SchemaError, match="has no value"):
            InvalidResponse.openapi_response()


class TestConversationsListResponse:
    """Test cases for ConversationsListResponse."""

    def test_constructor(self) -> None:
        """Test ConversationsListResponse with conversation details."""
        conversations = [
            ConversationDetails(
                conversation_id="123e4567-e89b-12d3-a456-426614174000",
                created_at="2024-01-01T00:00:00Z",
                last_message_at="2024-01-01T00:05:00Z",
                message_count=5,
                last_used_model="gpt-4",
                last_used_provider="openai",
                topic_summary="Test topic",
            )
        ]
        response = ConversationsListResponse(conversations=conversations)
        assert isinstance(response, AbstractSuccessfulResponse)
        assert len(response.conversations) == 1
        assert (
            response.conversations[0].conversation_id
            == "123e4567-e89b-12d3-a456-426614174000"
        )

    def test_empty_conversations(self) -> None:
        """Test ConversationsListResponse with empty conversations list."""
        response = ConversationsListResponse(conversations=[])
        assert response.conversations == []

    def test_missing_required_parameter(self) -> None:
        """Test ConversationsListResponse raises ValidationError when conversations is missing."""
        with pytest.raises(ValidationError):
            ConversationsListResponse()  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test ConversationsListResponse.openapi_response() method."""
        schema = ConversationsListResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = ConversationsListResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == ConversationsListResponse
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestConversationsListResponseV2:
    """Test cases for ConversationsListResponseV2."""

    def test_constructor(self) -> None:
        """Test ConversationsListResponseV2 with conversation data.

        Validate that ConversationsListResponseV2 stores provided
        ConversationListItemV2 entries correctly.

        Constructs a ConversationsListResponseV2 with a single list item
        and asserts the response is an AbstractSuccessfulResponse,
        contains one conversation, and preserves the conversation_id.
        """
        conversations = [
            ConversationListItemV2.model_construct(
                conversation_id="123e4567-e89b-12d3-a456-426614174000",
                topic_summary="Test topic",
                last_message_timestamp=1704067200.0,
            )
        ]
        response = ConversationsListResponseV2(conversations=conversations)
        assert isinstance(response, AbstractSuccessfulResponse)
        assert len(response.conversations) == 1
        assert (
            response.conversations[0].conversation_id
            == "123e4567-e89b-12d3-a456-426614174000"
        )

    def test_conversation_with_none_topic(self) -> None:
        """Test ConversationsListResponseV2 with conversation having None topic_summary."""
        conversations = [
            ConversationListItemV2.model_construct(
                conversation_id="conv-123",
                topic_summary=None,
                last_message_timestamp=1704067200.0,
            )
        ]
        response = ConversationsListResponseV2(conversations=conversations)
        assert response.conversations[0].topic_summary is None

    def test_missing_required_parameter(self) -> None:
        """Test ConversationsListResponseV2 raises ValidationError when conversations is missing."""
        with pytest.raises(ValidationError):
            ConversationsListResponseV2()  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test ConversationsListResponseV2.openapi_response() method."""
        schema = ConversationsListResponseV2.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = ConversationsListResponseV2.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == ConversationsListResponseV2
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestAgenticConversationGetResponse:
    """Test cases for AgenticConversationGetResponse."""

    def test_constructor(self) -> None:
        """Test AgenticConversationGetResponse stores envelope fields including chat_history."""
        response = AgenticConversationGetResponse(
            conversation_id="123e4567-e89b-12d3-a456-426614174000",
            created_at=datetime(2024, 1, 1, tzinfo=UTC),
            chat_history=[],
        )
        assert isinstance(response, AbstractSuccessfulResponse)
        assert response.turn_count == 0
        assert not response.chat_history

    def test_openapi_response(self) -> None:
        """Test AgenticConversationGetResponse.openapi_response() method."""
        schema = AgenticConversationGetResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        result = AgenticConversationGetResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == AgenticConversationGetResponse
        assert "example" in result["content"]["application/json"]
        assert len(model_examples) == 1


class TestAgenticConversationListResponse:
    """Test cases for AgenticConversationListResponse."""

    def test_constructor(self) -> None:
        """Test AgenticConversationListResponse stores conversation metadata."""
        conversations = [
            ConversationMetadata(
                conversation_id="123e4567-e89b-12d3-a456-426614174000",
                created_at=datetime(2024, 1, 1, tzinfo=UTC),
                topic_summary="Test topic",
            )
        ]
        response = AgenticConversationListResponse(conversations=conversations)
        assert isinstance(response, AbstractSuccessfulResponse)
        assert len(response.conversations) == 1
        assert (
            response.conversations[0].conversation_id
            == "123e4567-e89b-12d3-a456-426614174000"
        )

    def test_missing_required_parameter(self) -> None:
        """Test AgenticConversationListResponse raises when conversations is missing."""
        with pytest.raises(ValidationError):
            AgenticConversationListResponse()  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test AgenticConversationListResponse.openapi_response() method."""
        schema = AgenticConversationListResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        result = AgenticConversationListResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == AgenticConversationListResponse
        assert "example" in result["content"]["application/json"]
        assert len(model_examples) == 1


class TestFeedbackStatusUpdateResponse:
    """Test cases for FeedbackStatusUpdateResponse."""

    def test_constructor(self) -> None:
        """Test FeedbackStatusUpdateResponse with status dict.

        Verify that FeedbackStatusUpdateResponse accepts and preserves a status
        dictionary and is a successful response.

        Asserts that constructing FeedbackStatusUpdateResponse with a status
        dict produces an AbstractSuccessfulResponse instance and that its
        `.status` equals the provided dictionary.
        """
        status_dict = {
            "previous_status": True,
            "updated_status": False,
            "updated_by": "user/test",
            "timestamp": "2023-03-15 12:34:56",
        }
        response = FeedbackStatusUpdateResponse(status=status_dict)
        assert isinstance(response, AbstractSuccessfulResponse)
        assert response.status == status_dict

    def test_missing_required_parameter(self) -> None:
        """Test FeedbackStatusUpdateResponse raises ValidationError when status is missing."""
        with pytest.raises(ValidationError):
            FeedbackStatusUpdateResponse()  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test FeedbackStatusUpdateResponse.openapi_response() method."""
        schema = FeedbackStatusUpdateResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = FeedbackStatusUpdateResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == FeedbackStatusUpdateResponse
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestConversationUpdateResponse:
    """Test cases for ConversationUpdateResponse."""

    def test_constructor_success(self) -> None:
        """Test ConversationUpdateResponse with successful update."""
        response = ConversationUpdateResponse(
            conversation_id="123e4567-e89b-12d3-a456-426614174000",
            success=True,
        )
        assert isinstance(response, AbstractSuccessfulResponse)
        assert response.conversation_id == "123e4567-e89b-12d3-a456-426614174000"
        assert response.success is True
        assert response.model_dump()["message"] == "Topic summary updated successfully"

    def test_constructor_failure(self) -> None:
        """Test ConversationUpdateResponse with failed update."""
        response = ConversationUpdateResponse(conversation_id="conv-123", success=False)
        assert response.success is False
        assert response.model_dump()["message"] == "Topic summary was not updated"

    def test_missing_required_parameters(self) -> None:
        """Test ConversationUpdateResponse raises ValidationError when required fields missing."""
        with pytest.raises(ValidationError):
            ConversationUpdateResponse()  # pyright: ignore[reportCallIssue]
        with pytest.raises(ValidationError):
            ConversationUpdateResponse(
                conversation_id="conv-123"
            )  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test ConversationUpdateResponse.openapi_response() method."""
        schema = ConversationUpdateResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = ConversationUpdateResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == ConversationUpdateResponse
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestConfigurationResponse:
    """Test cases for ConfigurationResponse."""

    def test_constructor(self) -> None:
        """Test ConfigurationResponse with Configuration object."""
        # Create a minimal Configuration object for testing
        config = Configuration(
            name="test",
            service=ServiceConfiguration(
                host="localhost",
                port=8080,
                base_url=None,
                auth_enabled=True,
                workers=10,
                color_log=True,
                access_log=True,
                root_path="/.",
            ),
            ogx=OgxConfiguration(
                url=AnyHttpUrl("http://localhost:8321"),
                use_as_library_client=False,
                api_key=None,
                library_client_config_path=None,
                timeout=60,
                max_retries=10,
                retry_delay=10,
            ),
            user_data_collection=UserDataCollection(
                feedback_enabled=False,
                feedback_storage=None,
                transcripts_enabled=False,
                transcripts_storage=None,
            ),
        )  # pyright: ignore[reportCallIssue]
        response = ConfigurationResponse(configuration=config)
        assert isinstance(response, AbstractSuccessfulResponse)
        assert isinstance(response.configuration, Configuration)
        assert response.configuration.name == "test"

    def test_missing_required_parameter(self) -> None:
        """Test ConfigurationResponse raises ValidationError when configuration is missing."""
        with pytest.raises(ValidationError):
            ConfigurationResponse()  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test ConfigurationResponse.openapi_response() method."""
        schema = ConfigurationResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = ConfigurationResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == ConfigurationResponse
        assert "example" in result["content"]["application/json"]

        # Verify example count matches schema examples count (should be 1)
        assert expected_count == 1


class TestStreamingQueryResponse:
    """Test cases for StreamingQueryResponse."""

    def test_openapi_response_structure(self) -> None:
        """Test that openapi_response() returns correct structure."""
        result = StreamingQueryResponse.openapi_response()

        assert "description" in result
        assert "content" in result
        assert result["description"] == "Successful response"
        assert "model" not in result

        assert "text/event-stream" in result["content"]
        content = result["content"]["text/event-stream"]
        assert "schema" in content
        assert "example" in content

        schema = content["schema"]
        assert schema["type"] == "string"

    def test_model_json_schema_has_examples(self) -> None:
        """Test that model_json_schema() includes examples.

        Verify that StreamingQueryResponse.model_json_schema() exposes exactly one string example.

        Asserts that the returned schema contains an "examples" key, that it
        has exactly one item, and that the item is a string.
        """
        schema = StreamingQueryResponse.model_json_schema()
        assert "examples" in schema
        assert len(schema["examples"]) == 1
        assert isinstance(schema["examples"][0], str)


class TestAGUIResponse:
    """Test cases for AGUIResponse."""

    def test_openapi_response_is_sse_only(self) -> None:
        """The response is documented as a text/event-stream string, with no model."""
        result = AGUIResponse.openapi_response()

        assert result["description"] == "Successful response"
        assert "model" not in result
        assert list(result["content"]) == ["text/event-stream"]
        content = result["content"]["text/event-stream"]
        assert content["schema"] == {"type": "string"}
        assert content["example"] == AGUIResponse.model_json_schema()["examples"][0]

    def test_example_is_a_valid_agui_event_stream(self) -> None:
        """Every SSE line of the example parses as an AG-UI event."""
        example = AGUIResponse.model_json_schema()["examples"][0]
        frames = [frame for frame in example.split("\n\n") if frame]

        adapter: TypeAdapter[Event] = TypeAdapter(Event)
        events = [
            adapter.validate_json(frame.removeprefix("data: ")) for frame in frames
        ]

        assert all(frame.startswith("data: ") for frame in frames)
        assert events[0].type == EventType.RUN_STARTED
        assert events[-1].type == EventType.RUN_FINISHED


class TestMCPClientAuthOptionsResponse:
    """Test cases for MCPClientAuthOptionsResponse."""

    def test_constructor(self) -> None:
        """Test MCPClientAuthOptionsResponse with servers list."""
        servers = [
            MCPServerAuthInfo(name="github", client_auth_headers=["Authorization"]),
            MCPServerAuthInfo(
                name="gitlab", client_auth_headers=["Authorization", "X-API-Key"]
            ),
        ]
        response = MCPClientAuthOptionsResponse(servers=servers)
        assert isinstance(response, AbstractSuccessfulResponse)
        assert len(response.servers) == 2
        assert response.servers[0].name == "github"

    def test_empty_servers_list(self) -> None:
        """Test MCPClientAuthOptionsResponse with empty servers list."""
        response = MCPClientAuthOptionsResponse(servers=[])
        assert response.servers == []

    def test_openapi_response(self) -> None:
        """Test MCPClientAuthOptionsResponse.openapi_response() method.

        Verify the OpenAPI response structure and example presence for
        MCPClientAuthOptionsResponse.

        Asserts that the model's JSON schema defines examples (exactly one),
        and that openapi_response() returns a mapping with description
        "Successful response", the response model set to
        MCPClientAuthOptionsResponse, and an "example" entry under
        content/application/json.
        """
        schema = MCPClientAuthOptionsResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = MCPClientAuthOptionsResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == MCPClientAuthOptionsResponse
        assert "example" in result["content"]["application/json"]

        assert expected_count == 1


class TestRAGInfoResponse:
    """Test cases for RAGInfoResponse."""

    def test_constructor(self) -> None:
        """Test RAGInfoResponse with all fields."""
        response = RAGInfoResponse(
            id="vs_7b52a8cf-0fa3-489c-beab-27e061d102f3",
            name="Test RAG",
            created_at=1763391371,
            last_active_at=1763391371,
            usage_bytes=1024000,
            expires_at=None,
            object="vector_store",
            status="completed",
        )
        assert isinstance(response, AbstractSuccessfulResponse)
        assert response.id == "vs_7b52a8cf-0fa3-489c-beab-27e061d102f3"
        assert response.name == "Test RAG"
        assert response.created_at == 1763391371
        assert response.usage_bytes == 1024000
        assert response.object == "vector_store"
        assert response.status == "completed"

    def test_missing_required_parameters(self) -> None:
        """Test RAGInfoResponse raises ValidationError when required fields are missing."""
        with pytest.raises(ValidationError):
            RAGInfoResponse()  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test RAGInfoResponse.openapi_response() method."""
        schema = RAGInfoResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = RAGInfoResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == RAGInfoResponse
        assert "example" in result["content"]["application/json"]

        assert expected_count == 1


class TestRAGListResponse:
    """Test cases for RAGListResponse."""

    def test_constructor(self) -> None:
        """Test RAGListResponse with RAG list."""
        rags = [
            "vs_00000000-cafe-babe-0000-000000000000",
            "vs_7b52a8cf-0fa3-489c-beab-27e061d102f3",
        ]
        response = RAGListResponse(rags=rags)
        assert isinstance(response, AbstractSuccessfulResponse)
        assert len(response.rags) == 2
        assert response.rags[0] == "vs_00000000-cafe-babe-0000-000000000000"

    def test_empty_rags_list(self) -> None:
        """Test RAGListResponse with empty rags list."""
        response = RAGListResponse(rags=[])
        assert response.rags == []

    def test_missing_required_parameter(self) -> None:
        """Test RAGListResponse raises ValidationError when rags is missing."""
        with pytest.raises(ValidationError):
            RAGListResponse()  # pyright: ignore[reportCallIssue]

    def test_openapi_response(self) -> None:
        """Test RAGListResponse.openapi_response() method."""
        schema = RAGListResponse.model_json_schema()
        model_examples = schema.get("examples", [])
        expected_count = len(model_examples)

        result = RAGListResponse.openapi_response()
        assert result["description"] == "Successful response"
        assert result["model"] == RAGListResponse
        assert "example" in result["content"]["application/json"]

        assert expected_count == 1


class TestAbstractSuccessfulResponseOpenAPI:
    """Test cases for AbstractSuccessfulResponse.openapi_response() edge cases."""

    def test_openapi_response_requires_examples(self) -> None:
        """Test that openapi_response raises SchemaError if no examples found."""

        # Create a class without examples
        class NoExamplesResponse(AbstractSuccessfulResponse):
            """Class without examples."""

            field: str = "test"
            model_config: ConfigDict = {
                "json_schema_extra": {}
            }  # pyright: ignore[reportIncompatibleVariableOverride]

        with pytest.raises(SchemaError, match="Examples not found"):
            NoExamplesResponse.openapi_response()

    def test_openapi_response_structure(self) -> None:
        """Test that openapi_response returns correct structure."""
        result = ModelsResponse.openapi_response()
        assert "description" in result
        assert "model" in result
        assert "content" in result
        assert result["description"] == "Successful response"
        assert result["model"] == ModelsResponse
        assert "application/json" in result["content"]
        assert "example" in result["content"]["application/json"]
