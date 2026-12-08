"""Unit tests for the /streaming_query (v2) endpoint using Responses API."""

# pylint: disable=too-many-lines

from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse
from ogx_client import AsyncOgxClient
from opentelemetry import trace
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags
from pydantic_ai import CancellationToken
from pytest_mock import MockerFixture

from app.endpoints.streaming_query import (
    generate_response_with_compaction,
    streaming_query_endpoint_handler,
)
from configuration import AppConfig
from constants import (
    INTERRUPTED_RESPONSE_MESSAGE,
    MEDIA_TYPE_TEXT,
)
from models.api.requests import QueryRequest
from models.common.agents import AgentTurnArtifacts
from models.common.query import Attachment
from models.common.responses.responses_api_params import ResponsesApiParams
from models.common.turn_summary import (
    RAGContext,
    TurnSummary,
)
from models.config import Action
from utils.conversation_compaction import CompactionResult
from utils.otel_tracing import SpanAttributes, SpanEvents
from utils.query import consume_summarization_tokens
from utils.token_counter import TokenCounter

INTERRUPTED_INDICATOR = f"\n\n*{INTERRUPTED_RESPONSE_MESSAGE}*"

MOCK_AUTH_STREAMING = (
    "00000001-0001-0001-0001-000000000001",
    "mock_username",
    False,
    "mock_token",
)


@pytest.fixture(autouse=True, name="setup_configuration")
def setup_configuration_fixture() -> AppConfig:
    """Set up configuration for tests."""
    config_dict = {
        "name": "test",
        "service": {
            "host": "localhost",
            "port": 8080,
            "auth_enabled": False,
            "workers": 1,
            "color_log": True,
            "access_log": True,
        },
        "ogx": {
            "api_key": "test-key",
            "url": "http://test.com:1234",
            "use_as_library_client": False,
        },
        "user_data_collection": {
            "transcripts_enabled": False,
        },
        "mcp_servers": [],
        "conversation_cache": {
            "type": "noop",
        },
    }
    cfg = AppConfig()
    cfg.init_from_dict(config_dict)
    return cfg


class TestOLSCompatibilityIntegration:  # pylint: disable=too-few-public-methods
    """Integration tests for OLS compatibility."""

    def test_media_type_validation(self) -> None:
        """Test that media type validation works correctly."""
        valid_request = QueryRequest(
            query="test", media_type="application/json"
        )  # pyright: ignore[reportCallIssue]
        assert valid_request.media_type == "application/json"

        valid_request = QueryRequest(
            query="test", media_type="text/plain"
        )  # pyright: ignore[reportCallIssue]
        assert valid_request.media_type == "text/plain"

        with pytest.raises(ValueError, match="media_type must be either"):
            QueryRequest(
                query="test", media_type="invalid/type"
            )  # pyright: ignore[reportCallIssue]


# ============================================================================
# Endpoint Handler Tests
# ============================================================================


@pytest.fixture(name="dummy_request")
def dummy_request() -> Request:
    """Dummy request fixture for testing."""
    req = Request(scope={"type": "http", "headers": []})
    req.state.authorized_actions = set(Action)
    return req


class TestStreamingQueryEndpointHandler:
    """Tests for streaming_query_endpoint_handler function."""

    @pytest.mark.asyncio
    async def test_successful_streaming_query(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
    ) -> None:
        """Test successful streaming query."""
        query_request = QueryRequest(
            query="What is Kubernetes?"
        )  # pyright: ignore[reportCallIssue]

        mocker.patch("app.endpoints.streaming_query.configuration", setup_configuration)
        mocker.patch("app.endpoints.streaming_query.check_configuration_loaded")
        mocker.patch("app.endpoints.streaming_query.check_tokens_available")
        mocker.patch("app.endpoints.streaming_query.validate_model_provider_override")
        mocker.patch(
            "app.endpoints.streaming_query.build_rag_context",
            new=mocker.AsyncMock(return_value=RAGContext()),
        )

        mock_client = mocker.AsyncMock(spec=AsyncOgxClient)
        mock_client_holder = mocker.Mock()
        mock_client_holder.get_client.return_value = mock_client
        mocker.patch(
            "app.endpoints.streaming_query.AsyncOgxClientHolder",
            return_value=mock_client_holder,
        )

        mock_responses_params = mocker.Mock(spec=ResponsesApiParams)
        mock_responses_params.model = "provider1/model1"
        mock_responses_params.conversation = "conv_123"
        mock_responses_params.tools = None
        mock_responses_params.model_dump.return_value = {
            "input": "test",
            "model": "provider1/model1",
        }
        mocker.patch(
            "app.endpoints.streaming_query.prepare_responses_params",
            new=mocker.AsyncMock(return_value=mock_responses_params),
        )

        mocker.patch("app.endpoints.streaming_query.AzureEntraIDManager")
        mocker.patch(
            "app.endpoints.streaming_query.extract_provider_and_model_from_model_id",
            return_value=("provider1", "model1"),
        )
        mocker.patch("app.endpoints.streaming_query.recording.record_llm_call")

        async def mock_generator() -> AsyncIterator[str]:
            yield "data: test\n\n"

        mock_turn_summary = TurnSummary()
        mocker.patch(
            "app.endpoints.streaming_query.retrieve_agent_response_generator",
            new=mocker.AsyncMock(
                return_value=(mock_generator(), mock_turn_summary, AgentTurnArtifacts())
            ),
        )

        async def mock_generate_agent_response(
            *_args: Any, **_kwargs: Any
        ) -> AsyncIterator[str]:
            async for item in mock_generator():
                yield item

        mocker.patch(
            "app.endpoints.streaming_query.generate_agent_response",
            side_effect=mock_generate_agent_response,
        )
        mocker.patch(
            "app.endpoints.streaming_query.normalize_conversation_id",
            return_value="123",
        )

        response = await streaming_query_endpoint_handler(
            request=dummy_request,
            query_request=query_request,
            auth=MOCK_AUTH_STREAMING,
            mcp_headers={},
        )

        assert isinstance(response, StreamingResponse)
        assert response.media_type == "text/event-stream"

    @pytest.mark.asyncio
    async def test_streaming_query_text_media_type_header(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
    ) -> None:
        """Test streaming query uses plain text header when requested."""
        query_request = QueryRequest(
            query="What is Kubernetes?", media_type=MEDIA_TYPE_TEXT
        )  # pyright: ignore[reportCallIssue]

        mocker.patch("app.endpoints.streaming_query.configuration", setup_configuration)
        mocker.patch("app.endpoints.streaming_query.check_configuration_loaded")
        mocker.patch("app.endpoints.streaming_query.check_tokens_available")
        mocker.patch("app.endpoints.streaming_query.validate_model_provider_override")
        mocker.patch(
            "app.endpoints.streaming_query.build_rag_context",
            new=mocker.AsyncMock(return_value=RAGContext()),
        )

        mock_client = mocker.AsyncMock(spec=AsyncOgxClient)
        mock_client_holder = mocker.Mock()
        mock_client_holder.get_client.return_value = mock_client
        mocker.patch(
            "app.endpoints.streaming_query.AsyncOgxClientHolder",
            return_value=mock_client_holder,
        )

        mock_responses_params = mocker.Mock(spec=ResponsesApiParams)
        mock_responses_params.model = "provider1/model1"
        mock_responses_params.conversation = "conv_123"
        mock_responses_params.tools = None
        mock_responses_params.model_dump.return_value = {
            "input": "test",
            "model": "provider1/model1",
        }
        mocker.patch(
            "app.endpoints.streaming_query.prepare_responses_params",
            new=mocker.AsyncMock(return_value=mock_responses_params),
        )

        mocker.patch("app.endpoints.streaming_query.AzureEntraIDManager")
        mocker.patch(
            "app.endpoints.streaming_query.extract_provider_and_model_from_model_id",
            return_value=("provider1", "model1"),
        )
        mocker.patch("app.endpoints.streaming_query.recording.record_llm_call")

        async def mock_generator() -> AsyncIterator[str]:
            yield "data: test\n\n"

        mock_turn_summary = TurnSummary()
        mocker.patch(
            "app.endpoints.streaming_query.retrieve_agent_response_generator",
            new=mocker.AsyncMock(
                return_value=(mock_generator(), mock_turn_summary, AgentTurnArtifacts())
            ),
        )

        async def mock_generate_agent_response(
            *_args: Any, **_kwargs: Any
        ) -> AsyncIterator[str]:
            async for item in mock_generator():
                yield item

        mocker.patch(
            "app.endpoints.streaming_query.generate_agent_response",
            side_effect=mock_generate_agent_response,
        )
        mocker.patch(
            "app.endpoints.streaming_query.normalize_conversation_id",
            return_value="123",
        )

        response = await streaming_query_endpoint_handler(
            request=dummy_request,
            query_request=query_request,
            auth=MOCK_AUTH_STREAMING,
            mcp_headers={},
        )

        assert isinstance(response, StreamingResponse)
        assert response.media_type == MEDIA_TYPE_TEXT

    @pytest.mark.asyncio
    async def test_streaming_query_with_conversation(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
    ) -> None:
        """Test streaming query with existing conversation."""
        query_request = QueryRequest(
            query="What is Kubernetes?",
            conversation_id="123e4567-e89b-12d3-a456-426614174000",
        )  # pyright: ignore[reportCallIssue]

        mock_conversation = mocker.Mock()

        mocker.patch("app.endpoints.streaming_query.configuration", setup_configuration)
        mocker.patch("app.endpoints.streaming_query.check_configuration_loaded")
        mocker.patch("app.endpoints.streaming_query.check_tokens_available")
        mocker.patch("app.endpoints.streaming_query.validate_model_provider_override")
        mocker.patch(
            "app.endpoints.streaming_query.build_rag_context",
            new=mocker.AsyncMock(return_value=RAGContext()),
        )
        mocker.patch(
            "app.endpoints.streaming_query.normalize_conversation_id",
            return_value="normalized_123",
        )
        mock_validate_conv = mocker.patch(
            "app.endpoints.streaming_query.validate_and_retrieve_conversation",
            return_value=mock_conversation,
        )

        mock_client = mocker.AsyncMock(spec=AsyncOgxClient)
        mock_client_holder = mocker.Mock()
        mock_client_holder.get_client.return_value = mock_client
        mocker.patch(
            "app.endpoints.streaming_query.AsyncOgxClientHolder",
            return_value=mock_client_holder,
        )

        mock_responses_params = mocker.Mock(spec=ResponsesApiParams)
        mock_responses_params.model = "provider1/model1"
        mock_responses_params.conversation = "conv_123"
        mock_responses_params.tools = None
        mock_responses_params.model_dump.return_value = {
            "input": "test",
            "model": "provider1/model1",
        }
        mocker.patch(
            "app.endpoints.streaming_query.prepare_responses_params",
            new=mocker.AsyncMock(return_value=mock_responses_params),
        )

        mocker.patch("app.endpoints.streaming_query.AzureEntraIDManager")
        mocker.patch(
            "app.endpoints.streaming_query.extract_provider_and_model_from_model_id",
            return_value=("provider1", "model1"),
        )
        mocker.patch("app.endpoints.streaming_query.recording.record_llm_call")

        async def mock_generator() -> AsyncIterator[str]:
            yield "data: test\n\n"

        mock_turn_summary = TurnSummary()
        mocker.patch(
            "app.endpoints.streaming_query.retrieve_agent_response_generator",
            new=mocker.AsyncMock(
                return_value=(mock_generator(), mock_turn_summary, AgentTurnArtifacts())
            ),
        )

        async def mock_generate_agent_response(
            *_args: Any, **_kwargs: Any
        ) -> AsyncIterator[str]:
            async for item in mock_generator():
                yield item

        mocker.patch(
            "app.endpoints.streaming_query.generate_agent_response",
            side_effect=mock_generate_agent_response,
        )
        mocker.patch(
            "app.endpoints.streaming_query.normalize_conversation_id",
            return_value="123",
        )

        await streaming_query_endpoint_handler(
            request=dummy_request,
            query_request=query_request,
            auth=MOCK_AUTH_STREAMING,
            mcp_headers={},
        )

        mock_validate_conv.assert_called_once()

    @pytest.mark.asyncio
    async def test_streaming_query_with_attachments(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
    ) -> None:
        """Test streaming query with attachments validation."""
        query_request = QueryRequest(
            query="What is Kubernetes?",
            attachments=[
                Attachment(
                    attachment_type="log",
                    content_type="text/plain",
                    content="log content",
                )
            ],
        )  # pyright: ignore[reportCallIssue]

        mocker.patch("app.endpoints.streaming_query.configuration", setup_configuration)
        mocker.patch("app.endpoints.streaming_query.check_configuration_loaded")
        mocker.patch("app.endpoints.streaming_query.check_tokens_available")
        mocker.patch("app.endpoints.streaming_query.validate_model_provider_override")
        mocker.patch(
            "app.endpoints.streaming_query.build_rag_context",
            new=mocker.AsyncMock(return_value=RAGContext()),
        )
        mock_validate = mocker.patch(
            "app.endpoints.streaming_query.validate_attachments_metadata"
        )

        mock_client = mocker.AsyncMock(spec=AsyncOgxClient)
        mock_client_holder = mocker.Mock()
        mock_client_holder.get_client.return_value = mock_client
        mocker.patch(
            "app.endpoints.streaming_query.AsyncOgxClientHolder",
            return_value=mock_client_holder,
        )

        mock_responses_params = mocker.Mock(spec=ResponsesApiParams)
        mock_responses_params.model = "provider1/model1"
        mock_responses_params.conversation = "conv_123"
        mock_responses_params.tools = None
        mock_responses_params.model_dump.return_value = {
            "input": "test",
            "model": "provider1/model1",
        }
        mocker.patch(
            "app.endpoints.streaming_query.prepare_responses_params",
            new=mocker.AsyncMock(return_value=mock_responses_params),
        )

        mocker.patch("app.endpoints.streaming_query.AzureEntraIDManager")
        mocker.patch(
            "app.endpoints.streaming_query.extract_provider_and_model_from_model_id",
            return_value=("provider1", "model1"),
        )
        mocker.patch("app.endpoints.streaming_query.recording.record_llm_call")

        async def mock_generator() -> AsyncIterator[str]:
            yield "data: test\n\n"

        mock_turn_summary = TurnSummary()
        mocker.patch(
            "app.endpoints.streaming_query.retrieve_agent_response_generator",
            new=mocker.AsyncMock(
                return_value=(mock_generator(), mock_turn_summary, AgentTurnArtifacts())
            ),
        )

        async def mock_generate_agent_response(
            *_args: Any, **_kwargs: Any
        ) -> AsyncIterator[str]:
            async for item in mock_generator():
                yield item

        mocker.patch(
            "app.endpoints.streaming_query.generate_agent_response",
            side_effect=mock_generate_agent_response,
        )
        mocker.patch(
            "app.endpoints.streaming_query.normalize_conversation_id",
            return_value="123",
        )

        await streaming_query_endpoint_handler(
            request=dummy_request,
            query_request=query_request,
            auth=MOCK_AUTH_STREAMING,
            mcp_headers={},
        )

        mock_validate.assert_called_once_with(query_request.attachments)

    @pytest.mark.asyncio
    async def test_streaming_query_azure_token_refresh(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
    ) -> None:
        """Test streaming query refreshes Azure token when needed."""
        query_request = QueryRequest(
            query="What is Kubernetes?"
        )  # pyright: ignore[reportCallIssue]

        mocker.patch("app.endpoints.streaming_query.configuration", setup_configuration)
        mocker.patch("app.endpoints.streaming_query.check_configuration_loaded")
        mocker.patch("app.endpoints.streaming_query.check_tokens_available")
        mocker.patch("app.endpoints.streaming_query.validate_model_provider_override")
        mocker.patch(
            "app.endpoints.streaming_query.build_rag_context",
            new=mocker.AsyncMock(return_value=RAGContext()),
        )

        mock_client = mocker.AsyncMock(spec=AsyncOgxClient)
        mock_updated_client = mocker.AsyncMock(spec=AsyncOgxClient)
        mock_client_holder = mocker.Mock()
        mock_client_holder.get_client.return_value = mock_client
        mock_client_holder.update_azure_token = mocker.AsyncMock(
            return_value=mock_updated_client
        )
        mocker.patch(
            "app.endpoints.streaming_query.AsyncOgxClientHolder",
            return_value=mock_client_holder,
        )

        mock_responses_params = mocker.Mock(spec=ResponsesApiParams)
        mock_responses_params.model = "azure/model1"
        mock_responses_params.conversation = "conv_123"
        mock_responses_params.tools = None
        mock_responses_params.model_dump.return_value = {
            "input": "test",
            "model": "azure/model1",
        }
        mocker.patch(
            "app.endpoints.streaming_query.prepare_responses_params",
            new=mocker.AsyncMock(return_value=mock_responses_params),
        )

        mock_azure_manager = mocker.Mock()
        mock_azure_manager.is_entra_id_configured = True
        mock_azure_manager.is_token_expired = True
        mock_azure_manager.refresh_token.return_value = True
        mocker.patch(
            "app.endpoints.streaming_query.AzureEntraIDManager",
            return_value=mock_azure_manager,
        )

        mocker.patch(
            "app.endpoints.streaming_query.extract_provider_and_model_from_model_id",
            return_value=("azure", "model1"),
        )
        mocker.patch("app.endpoints.streaming_query.recording.record_llm_call")

        async def mock_generator() -> AsyncIterator[str]:
            yield "data: test\n\n"

        mock_turn_summary = TurnSummary()
        mocker.patch(
            "app.endpoints.streaming_query.retrieve_agent_response_generator",
            new=mocker.AsyncMock(
                return_value=(mock_generator(), mock_turn_summary, AgentTurnArtifacts())
            ),
        )

        async def mock_generate_agent_response(
            *_args: Any, **_kwargs: Any
        ) -> AsyncIterator[str]:
            async for item in mock_generator():
                yield item

        mocker.patch(
            "app.endpoints.streaming_query.generate_agent_response",
            side_effect=mock_generate_agent_response,
        )
        mocker.patch(
            "app.endpoints.streaming_query.normalize_conversation_id",
            return_value="123",
        )

        await streaming_query_endpoint_handler(
            request=dummy_request,
            query_request=query_request,
            auth=MOCK_AUTH_STREAMING,
            mcp_headers={},
        )

        mock_client_holder.update_azure_token.assert_called_once()


async def _drain_response(response: StreamingResponse) -> None:
    """Consume a StreamingResponse body to trigger the generator."""
    async for _ in response.body_iterator:
        pass


class TestStreamRegistrationInHandler:
    """The handler registers the run before it chooses the response path (LCORE-4733)."""

    @staticmethod
    def _mock_dependencies(
        mocker: MockerFixture, setup_configuration: AppConfig
    ) -> dict[str, Any]:
        """Patch what the handler touches before it hands the stream over."""
        mocker.patch("app.endpoints.streaming_query.configuration", setup_configuration)
        mocker.patch("app.endpoints.streaming_query.check_configuration_loaded")
        mocker.patch("app.endpoints.streaming_query.check_tokens_available")
        mocker.patch("app.endpoints.streaming_query.validate_model_provider_override")
        mocker.patch(
            "app.endpoints.streaming_query.build_rag_context",
            new=mocker.AsyncMock(return_value=RAGContext()),
        )
        mock_client_holder = mocker.Mock()
        mock_client_holder.get_client.return_value = mocker.AsyncMock(
            spec=AsyncOgxClient
        )
        mocker.patch(
            "app.endpoints.streaming_query.AsyncOgxClientHolder",
            return_value=mock_client_holder,
        )
        responses_params = mocker.Mock(spec=ResponsesApiParams)
        responses_params.model = "provider1/model1"
        responses_params.conversation = "conv_123"
        responses_params.tools = None
        mocker.patch(
            "app.endpoints.streaming_query.prepare_responses_params",
            new=mocker.AsyncMock(return_value=responses_params),
        )
        mocker.patch("app.endpoints.streaming_query.AzureEntraIDManager")
        mocker.patch(
            "app.endpoints.streaming_query.extract_provider_and_model_from_model_id",
            return_value=("provider1", "model1"),
        )
        mocker.patch("app.endpoints.streaming_query.recording.record_llm_call")
        mocker.patch(
            "app.endpoints.streaming_query.normalize_conversation_id",
            return_value="conv_123",
        )
        mocker.patch("app.endpoints.streaming_query.get_suid", return_value="req_1")
        calls: list[str] = []

        def _record(name: str) -> bool:
            calls.append(name)
            return False

        mocker.patch(
            "app.endpoints.streaming_query.register_stream",
            side_effect=lambda *_args: _record("register"),
        )
        mocker.patch(
            "app.endpoints.streaming_query.needs_compaction_path",
            new=mocker.AsyncMock(side_effect=lambda *_args: _record("choose path")),
        )
        return {"calls": calls}

    @pytest.mark.asyncio
    async def test_registers_the_run_before_choosing_the_response_path(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
    ) -> None:
        """The entry carries the request id, the user, the run's token and the conversation."""
        mocks = self._mock_dependencies(mocker, setup_configuration)
        seen_contexts: list[Any] = []

        async def fake_retrieve(
            **kwargs: Any,
        ) -> tuple[AsyncIterator[str], TurnSummary, AgentTurnArtifacts]:
            seen_contexts.append(kwargs["context"])

            async def events() -> AsyncIterator[str]:
                yield "data: test\n\n"

            return events(), TurnSummary(), AgentTurnArtifacts()

        mocker.patch(
            "app.endpoints.streaming_query.retrieve_agent_response_generator",
            new=fake_retrieve,
        )
        mocker.patch("app.endpoints.streaming_query.generate_agent_response")
        register = mocker.patch(
            "app.endpoints.streaming_query.register_stream",
            side_effect=lambda *_args: mocks["calls"].append("register"),
        )

        await streaming_query_endpoint_handler(
            request=dummy_request,
            query_request=QueryRequest(
                query="What is Kubernetes?"
            ),  # pyright: ignore[reportCallIssue]
            auth=MOCK_AUTH_STREAMING,
            mcp_headers={},
        )

        assert mocks["calls"] == ["register", "choose path"]
        context = seen_contexts[0]
        register.assert_called_once_with(
            "req_1", MOCK_AUTH_STREAMING[0], context.cancellation_token, "conv_123"
        )

    @pytest.mark.asyncio
    async def test_a_failure_before_the_stream_starts_deregisters_the_run(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
    ) -> None:
        """When the response cannot be built, the entry does not outlive the request."""
        self._mock_dependencies(mocker, setup_configuration)
        mocker.patch(
            "app.endpoints.streaming_query.retrieve_agent_response_generator",
            new=mocker.AsyncMock(
                side_effect=HTTPException(status_code=500, detail="no agent")
            ),
        )
        deregister = mocker.patch("app.endpoints.streaming_query.deregister_stream")

        with pytest.raises(HTTPException):
            await streaming_query_endpoint_handler(
                request=dummy_request,
                query_request=QueryRequest(
                    query="What is Kubernetes?"
                ),  # pyright: ignore[reportCallIssue]
                auth=MOCK_AUTH_STREAMING,
                mcp_headers={},
            )

        deregister.assert_called_once_with("req_1")


class TestStreamingQueryOtelInstrumentation:
    """Tests for OpenTelemetry instrumentation in the streaming query endpoint."""

    def _setup_common_mocks(
        self,
        mocker: MockerFixture,
        setup_configuration: AppConfig,
        tracer: Any,
    ) -> None:
        """Set up common mocks for OTEL tests."""
        mocker.patch("app.endpoints.streaming_query.configuration", setup_configuration)
        mocker.patch("app.endpoints.streaming_query.check_configuration_loaded")
        mocker.patch("app.endpoints.streaming_query.check_tokens_available")
        mocker.patch("app.endpoints.streaming_query.validate_model_provider_override")
        mocker.patch(
            "app.endpoints.streaming_query.build_rag_context",
            new=mocker.AsyncMock(return_value=RAGContext()),
        )
        mocker.patch(
            "app.endpoints.streaming_query.check_mcp_auth",
            new=mocker.AsyncMock(),
        )

        mock_client = mocker.AsyncMock(spec=AsyncOgxClient)
        mock_client_holder = mocker.Mock()
        mock_client_holder.get_client.return_value = mock_client
        mocker.patch(
            "app.endpoints.streaming_query.AsyncOgxClientHolder",
            return_value=mock_client_holder,
        )

        mock_responses_params = mocker.Mock(spec=ResponsesApiParams)
        mock_responses_params.model = "provider1/model1"
        mock_responses_params.conversation = "conv_123"
        mock_responses_params.tools = None
        mock_responses_params.model_dump.return_value = {
            "input": "test",
            "model": "provider1/model1",
        }
        mocker.patch(
            "app.endpoints.streaming_query.prepare_responses_params",
            new=mocker.AsyncMock(return_value=mock_responses_params),
        )

        mocker.patch("app.endpoints.streaming_query.AzureEntraIDManager")
        mocker.patch(
            "app.endpoints.streaming_query.extract_provider_and_model_from_model_id",
            return_value=("provider1", "model1"),
        )
        mocker.patch("app.endpoints.streaming_query.recording.record_llm_call")

        async def mock_generator() -> AsyncIterator[str]:
            yield "data: test\n\n"

        mock_turn_summary = TurnSummary()
        mocker.patch(
            "app.endpoints.streaming_query.retrieve_agent_response_generator",
            new=mocker.AsyncMock(
                return_value=(mock_generator(), mock_turn_summary, AgentTurnArtifacts())
            ),
        )

        async def mock_generate_agent_response(
            *_args: Any, **_kwargs: Any
        ) -> AsyncIterator[str]:
            async for item in mock_generator():
                yield item
            if span := _kwargs.get("root_span"):
                span.end()

        mocker.patch(
            "app.endpoints.streaming_query.generate_agent_response",
            side_effect=mock_generate_agent_response,
        )
        mocker.patch(
            "app.endpoints.streaming_query.normalize_conversation_id",
            return_value="123",
        )

        mocker.patch("app.endpoints.streaming_query.tracer", tracer)
        mocker.patch(
            "app.endpoints.streaming_query.anonymize_value",
            side_effect=lambda v: f"[anon:{v}]",
        )

    @pytest.mark.asyncio
    async def test_creates_root_span(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that the handler creates a root span with the correct name."""
        tracer, exporter = otel
        self._setup_common_mocks(mocker, setup_configuration, tracer)

        response = await streaming_query_endpoint_handler(
            request=dummy_request,
            query_request=QueryRequest(
                query="test"
            ),  # pyright: ignore[reportCallIssue]
            auth=MOCK_AUTH_STREAMING,
            mcp_headers={},
        )
        await _drain_response(response)

        spans = exporter.get_finished_spans()
        root_spans = [s for s in spans if s.name == "streaming_query.handle_request"]
        assert len(root_spans) == 1

    @pytest.mark.asyncio
    async def test_sets_initial_span_attributes(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that initial span attributes are set for user ID, input, and attachments."""
        tracer, exporter = otel
        self._setup_common_mocks(mocker, setup_configuration, tracer)

        response = await streaming_query_endpoint_handler(
            request=dummy_request,
            query_request=QueryRequest(
                query="What is Kubernetes?"
            ),  # pyright: ignore[reportCallIssue]
            auth=MOCK_AUTH_STREAMING,
            mcp_headers={},
        )
        await _drain_response(response)

        spans = exporter.get_finished_spans()
        root = [s for s in spans if s.name == "streaming_query.handle_request"][0]
        assert root.attributes is not None
        assert root.attributes[SpanAttributes.USER_ID] == (
            "[anon:00000001-0001-0001-0001-000000000001]"
        )
        assert root.attributes[SpanAttributes.INPUT] == "What is Kubernetes?"
        assert root.attributes[SpanAttributes.REQUEST_ATTACHMENTS_COUNT] == 0

    @pytest.mark.asyncio
    async def test_sets_attachments_count_when_present(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that attachment count reflects actual attachments."""
        tracer, exporter = otel
        self._setup_common_mocks(mocker, setup_configuration, tracer)
        mocker.patch("app.endpoints.streaming_query.validate_attachments_metadata")

        query_request = QueryRequest(
            query="test",
            attachments=[
                Attachment(
                    attachment_type="log",
                    content_type="text/plain",
                    content="log1",
                ),
                Attachment(
                    attachment_type="log",
                    content_type="text/plain",
                    content="log2",
                ),
            ],
        )  # pyright: ignore[reportCallIssue]

        response = await streaming_query_endpoint_handler(
            request=dummy_request,
            query_request=query_request,
            auth=MOCK_AUTH_STREAMING,
            mcp_headers={},
        )
        await _drain_response(response)

        spans = exporter.get_finished_spans()
        root = [s for s in spans if s.name == "streaming_query.handle_request"][0]
        assert root.attributes is not None
        assert root.attributes[SpanAttributes.REQUEST_ATTACHMENTS_COUNT] == 2

    @pytest.mark.asyncio
    async def test_emits_validation_completed_event(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that VALIDATION_COMPLETED event is emitted after validation."""
        tracer, exporter = otel
        self._setup_common_mocks(mocker, setup_configuration, tracer)

        response = await streaming_query_endpoint_handler(
            request=dummy_request,
            query_request=QueryRequest(
                query="test"
            ),  # pyright: ignore[reportCallIssue]
            auth=MOCK_AUTH_STREAMING,
            mcp_headers={},
        )
        await _drain_response(response)

        spans = exporter.get_finished_spans()
        root = [s for s in spans if s.name == "streaming_query.handle_request"][0]
        event_names = [e.name for e in root.events]
        assert SpanEvents.VALIDATION_COMPLETED in event_names

    @pytest.mark.asyncio
    async def test_passes_root_span_to_generate_agent_response(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that root_span is forwarded to generate_agent_response."""
        tracer, _exporter = otel
        self._setup_common_mocks(mocker, setup_configuration, tracer)

        mock_gen = mocker.patch(
            "app.endpoints.streaming_query.generate_agent_response",
        )

        async def gen_side_effect(*_a: Any, **_kw: Any) -> AsyncIterator[str]:
            yield "data: test\n\n"

        mock_gen.side_effect = gen_side_effect

        response = await streaming_query_endpoint_handler(
            request=dummy_request,
            query_request=QueryRequest(
                query="test"
            ),  # pyright: ignore[reportCallIssue]
            auth=MOCK_AUTH_STREAMING,
            mcp_headers={},
        )
        await _drain_response(response)

        mock_gen.assert_called_once()
        assert mock_gen.call_args.kwargs["root_span"] is not None

    @pytest.mark.asyncio
    async def test_span_ended_on_exception(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that root span is ended when an exception occurs."""
        tracer, exporter = otel
        self._setup_common_mocks(mocker, setup_configuration, tracer)

        mocker.patch(
            "app.endpoints.streaming_query.check_configuration_loaded",
            side_effect=HTTPException(status_code=500, detail="not loaded"),
        )

        with pytest.raises(HTTPException):
            await streaming_query_endpoint_handler(
                request=dummy_request,
                query_request=QueryRequest(
                    query="test"
                ),  # pyright: ignore[reportCallIssue]
                auth=MOCK_AUTH_STREAMING,
                mcp_headers={},
            )

        spans = exporter.get_finished_spans()
        root_spans = [s for s in spans if s.name == "streaming_query.handle_request"]
        assert len(root_spans) == 1

    @pytest.mark.asyncio
    async def test_child_spans_nested_under_root(
        self,
        dummy_request: Request,  # pylint: disable=redefined-outer-name
        setup_configuration: AppConfig,
        mocker: MockerFixture,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that child spans created during the request nest under root."""
        tracer, exporter = otel
        self._setup_common_mocks(mocker, setup_configuration, tracer)

        async def mock_generate_with_child(
            *_args: Any, **_kwargs: Any
        ) -> AsyncIterator[str]:
            root_span = _kwargs.get("root_span")
            if root_span is not None:
                parent_ctx = trace.set_span_in_context(root_span)
                child = tracer.start_span("child.operation", context=parent_ctx)
                child.end()
                root_span.end()
            yield "data: test\n\n"

        mocker.patch(
            "app.endpoints.streaming_query.generate_agent_response",
            side_effect=mock_generate_with_child,
        )

        response = await streaming_query_endpoint_handler(
            request=dummy_request,
            query_request=QueryRequest(
                query="test"
            ),  # pyright: ignore[reportCallIssue]
            auth=MOCK_AUTH_STREAMING,
            mcp_headers={},
        )
        await _drain_response(response)

        spans = exporter.get_finished_spans()
        root_spans = [s for s in spans if s.name == "streaming_query.handle_request"]
        assert len(root_spans) == 1
        child_spans = [s for s in spans if s.parent is not None]
        assert len(child_spans) >= 1
        for child in child_spans:
            assert child.parent is not None  # pyright narrowing
            assert root_spans[0].context is not None  # pyright narrowing
            assert child.parent.span_id == root_spans[0].context.span_id


class TestGenerateResponseWithCompaction:
    """Tests for the compaction-aware SSE generator."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("compacted", "expected_status"),
        [(False, "full"), (True, "summarized")],
    )
    async def test_threads_context_status_to_agent_response(
        self,
        mocker: MockerFixture,
        compacted: bool,
        expected_status: str,
    ) -> None:
        """Test the CompactionResult outcome reaches generate_agent_response."""
        responses_params = ResponsesApiParams.model_validate(
            {
                "model": "provider1/model1",
                "input": "What is OpenShift?",
                "conversation": "conv_123",
                "stream": True,
                "store": True,
            }
        )

        context = mocker.Mock()
        context.conversation_id = "conv_123"
        context.request_id = "req_123"
        context.user_id = "user_123"
        context.skip_userid_check = False
        context.client = mocker.AsyncMock()
        context.inline_rag_context = RAGContext()
        context.query_request = QueryRequest(
            query="What is OpenShift?"
        )  # pyright: ignore[reportCallIssue]

        compaction_result = CompactionResult(
            responses_params,
            compacted=compacted,
            summarization_usage=TokenCounter(input_tokens=640, output_tokens=72),
        )

        compaction_kwargs: dict[str, Any] = {}

        async def fake_apply_compaction(
            *_args: Any, **kwargs: Any
        ) -> AsyncIterator[CompactionResult]:
            compaction_kwargs.update(kwargs)
            yield compaction_result

        mocker.patch(
            "app.endpoints.streaming_query.apply_compaction",
            new=fake_apply_compaction,
        )
        mocker.patch(
            "app.endpoints.streaming_query.configured_conversation_cache",
            return_value=None,
        )
        mock_config = mocker.Mock()
        mock_config.shields = []
        mocker.patch("app.endpoints.streaming_query.configuration", mock_config)

        async def inner_generator() -> AsyncIterator[str]:
            yield "data: test\n\n"

        mocker.patch(
            "app.endpoints.streaming_query.retrieve_agent_response_generator",
            new=mocker.AsyncMock(
                return_value=(inner_generator(), TurnSummary(), AgentTurnArtifacts())
            ),
        )

        captured_kwargs: dict[str, Any] = {}

        async def fake_generate_agent_response(
            *_args: Any, **kwargs: Any
        ) -> AsyncIterator[str]:
            captured_kwargs.update(kwargs)
            yield "data: end\n\n"

        mocker.patch(
            "app.endpoints.streaming_query.generate_agent_response",
            new=fake_generate_agent_response,
        )

        events = [
            event
            async for event in generate_response_with_compaction(
                context=context,
                responses_params=responses_params,
                endpoint_path="/v1/streaming_query",
                root_span=NonRecordingSpan(
                    SpanContext(
                        trace_id=0x1,
                        span_id=0x2,
                        is_remote=False,
                        trace_flags=TraceFlags(0x01),
                    )
                ),
            )
        ]

        assert events  # the start event plus the delegated events
        assert captured_kwargs["context_status"] == expected_status
        # The summarization calls are recorded under this endpoint and charged
        # to the user of the request (LCORE-3910).
        assert compaction_kwargs["endpoint_path"] == "/v1/streaming_query"
        charge = compaction_kwargs["charge"]
        assert charge.func is consume_summarization_tokens
        assert charge.args == ("user_123",)
        # Their usage is handed on to be reported in the end event.
        assert captured_kwargs["summarization_usage"] == TokenCounter(
            input_tokens=640, output_tokens=72
        )

    @pytest.mark.asyncio
    async def test_deregisters_the_stream_at_the_end(
        self, mocker: MockerFixture
    ) -> None:
        """The compaction path removes the run from the registry at its end (LCORE-4733)."""
        responses_params = ResponsesApiParams.model_validate(
            {
                "model": "provider1/model1",
                "input": "What is OpenShift?",
                "conversation": "conv_123",
                "stream": True,
                "store": True,
            }
        )
        context = mocker.Mock()
        context.conversation_id = "conv_123"
        context.request_id = "req_123"
        context.user_id = "user_123"
        context.skip_userid_check = False
        context.client = mocker.AsyncMock()
        context.inline_rag_context = RAGContext()
        context.cancellation_token = CancellationToken()
        context.query_request = QueryRequest(
            query="What is OpenShift?"
        )  # pyright: ignore[reportCallIssue]

        async def fake_apply_compaction(
            *_args: Any, **_kwargs: Any
        ) -> AsyncIterator[CompactionResult]:
            yield CompactionResult(responses_params, compacted=False)

        mocker.patch(
            "app.endpoints.streaming_query.apply_compaction",
            new=fake_apply_compaction,
        )
        mocker.patch(
            "app.endpoints.streaming_query.configured_conversation_cache",
            return_value=None,
        )
        mocker.patch("app.endpoints.streaming_query.configuration", mocker.Mock())

        async def inner_generator() -> AsyncIterator[str]:
            yield "data: test\n\n"

        mocker.patch(
            "app.endpoints.streaming_query.retrieve_agent_response_generator",
            new=mocker.AsyncMock(
                return_value=(inner_generator(), TurnSummary(), AgentTurnArtifacts())
            ),
        )

        async def fake_generate_agent_response(
            *_args: Any, **_kwargs: Any
        ) -> AsyncIterator[str]:
            yield "data: end\n\n"

        mocker.patch(
            "app.endpoints.streaming_query.generate_agent_response",
            new=fake_generate_agent_response,
        )
        mocker.patch(
            "app.endpoints.streaming_query.request_redactor", return_value=None
        )
        deregister = mocker.patch("app.endpoints.streaming_query.deregister_stream")

        stream = generate_response_with_compaction(
            context=context,
            responses_params=responses_params,
            endpoint_path="/v1/streaming_query",
            root_span=NonRecordingSpan(
                SpanContext(
                    trace_id=0x1,
                    span_id=0x2,
                    is_remote=False,
                    trace_flags=TraceFlags(0x01),
                )
            ),
        )
        first = await anext(stream)

        assert '"event": "start"' in first
        deregister.assert_not_called()

        _ = [event async for event in stream]

        deregister.assert_called_once_with("req_123")
