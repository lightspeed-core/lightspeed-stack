"""Unit tests for utils/query.py functions."""

# pylint: disable=too-many-lines

import base64
import sqlite3
from typing import Any

import psycopg2
import pytest
from fastapi import HTTPException
from ogx_client import ApiException
from pydantic_ai.messages import ImageUrl
from pytest_mock import MockerFixture
from sqlalchemy.exc import SQLAlchemyError

from cache.cache_entry import CacheEntry
from cache.cache_error import CacheError
from configuration import AppConfig
from models.api.requests import QueryRequest
from models.api.responses.error import (
    InternalServerErrorResponse,
    PromptTooLongResponse,
    QuotaExceededResponse,
)
from models.common.query import Attachment
from models.common.turn_summary import (
    ToolCallSummary,
    ToolResultSummary,
    TurnSummary,
)
from models.config import Action
from models.database.conversations import UserConversation, UserTurn
from tests.unit import config_dict
from utils.query import (
    build_multimodal_input,
    consume_query_tokens,
    consume_summarization_tokens,
    extract_provider_and_model_from_model_id,
    handle_known_apistatus_errors,
    is_transcripts_enabled,
    persist_user_conversation_details,
    prepare_input,
    store_conversation_into_cache,
    store_query_results,
    update_conversation_topic_summary,
    validate_attachments_metadata,
    validate_model_provider_override,
)
from utils.token_counter import TokenCounter


@pytest.fixture(name="mock_config")
def mock_config_fixture() -> AppConfig:
    """Create a mock configuration for tests."""
    cfg = AppConfig()
    cfg.init_from_dict(config_dict)
    return cfg


class TestStoreConversationIntoCache:
    """Tests for store_conversation_into_cache function."""

    def test_store_with_cache_configured(self, mocker: MockerFixture) -> None:
        """Test storing conversation when cache is configured."""
        mock_config = mocker.Mock(spec=AppConfig)
        mock_cache = mocker.Mock()
        mock_config.conversation_cache = mock_cache
        mock_config.conversation_cache_configuration = mocker.Mock()
        mock_config.conversation_cache_configuration.type = "sqlite"
        mocker.patch("utils.query.configuration", mock_config)

        cache_entry = CacheEntry(
            query="test query",
            response="test response",
            provider="test_provider",
            model="test_model",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
        )

        store_conversation_into_cache(
            user_id="test_user",
            conversation_id="test_conv",
            cache_entry=cache_entry,
            skip_userid_check=False,
            topic_summary="Test topic",
        )

        mock_cache.insert_or_append.assert_called_once_with(
            "test_user", "test_conv", cache_entry, False
        )
        mock_cache.set_topic_summary.assert_called_once_with(
            "test_user", "test_conv", "Test topic", False
        )

    def test_store_without_topic_summary(self, mocker: MockerFixture) -> None:
        """Test storing conversation without topic summary."""
        mock_config = mocker.Mock(spec=AppConfig)
        mock_cache = mocker.Mock()
        mock_config.conversation_cache = mock_cache
        mock_config.conversation_cache_configuration = mocker.Mock()
        mock_config.conversation_cache_configuration.type = "sqlite"

        cache_entry = CacheEntry(
            query="test query",
            response="test response",
            provider="test_provider",
            model="test_model",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
        )

        mocker.patch("utils.query.configuration", mock_config)
        store_conversation_into_cache(
            user_id="test_user",
            conversation_id="test_conv",
            cache_entry=cache_entry,
            skip_userid_check=False,
            topic_summary=None,
        )

        mock_cache.insert_or_append.assert_called_once()
        mock_cache.set_topic_summary.assert_not_called()

    def test_store_redacts_shell_history(self, mocker: MockerFixture) -> None:
        """Test <shell_history> blocks are redacted before reaching the cache."""
        mock_config = mocker.Mock(spec=AppConfig)
        mock_cache = mocker.Mock()
        mock_config.conversation_cache = mock_cache
        mock_config.conversation_cache_configuration = mocker.Mock()
        mock_config.conversation_cache_configuration.type = "postgres"
        mocker.patch("utils.query.configuration", mock_config)

        secret = "<shell_history>export TOKEN=s3cret</shell_history>"
        redacted = "<shell_history>[REDACTED]</shell_history>"
        cache_entry = CacheEntry(
            query=f"fix this {secret}",
            response=f"you ran {secret}",
            provider="test_provider",
            model="test_model",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
            tool_calls=[
                ToolCallSummary(id="c1", name="run", args={"cmd": secret}),
            ],
            tool_results=[
                ToolResultSummary(id="c1", status="success", content=secret, round=1),
            ],
        )

        store_conversation_into_cache(
            user_id="test_user",
            conversation_id="test_conv",
            cache_entry=cache_entry,
            skip_userid_check=False,
            topic_summary=f"Topic {secret}",
        )

        stored_entry = mock_cache.insert_or_append.call_args[0][2]
        assert stored_entry.query == f"fix this {redacted}"
        assert stored_entry.response == f"you ran {redacted}"
        assert stored_entry.tool_calls is not None
        assert stored_entry.tool_calls[0].args == {"cmd": redacted}
        assert stored_entry.tool_results is not None
        assert stored_entry.tool_results[0].content == redacted
        assert stored_entry.provider == "test_provider"
        assert cache_entry.query == f"fix this {secret}"
        mock_cache.set_topic_summary.assert_called_once_with(
            "test_user", "test_conv", f"Topic {redacted}", False
        )

    def test_store_with_cache_not_initialized(self, mocker: MockerFixture) -> None:
        """Test storing when cache is configured but not initialized."""
        mock_config = mocker.Mock(spec=AppConfig)
        mock_config.conversation_cache = None
        mock_config.conversation_cache_configuration = mocker.Mock()
        mock_config.conversation_cache_configuration.type = "sqlite"

        cache_entry = CacheEntry(
            query="test query",
            response="test response",
            provider="test_provider",
            model="test_model",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
        )

        # Should not raise an exception, just log a warning
        mocker.patch("utils.query.configuration", mock_config)
        store_conversation_into_cache(
            user_id="test_user",
            conversation_id="test_conv",
            cache_entry=cache_entry,
            skip_userid_check=False,
            topic_summary=None,
        )


class TestValidateModelProviderOverride:
    """Tests for validate_model_provider_override function."""

    def test_allowed_with_action(self) -> None:
        """Test that override is allowed when user has MODEL_OVERRIDE action."""
        validate_model_provider_override("model1", "provider1", {Action.MODEL_OVERRIDE})

    def test_rejected_without_action(self) -> None:
        """Test that override is rejected when user lacks MODEL_OVERRIDE action."""
        with pytest.raises(HTTPException) as exc_info:
            validate_model_provider_override("model1", "provider1", set())
        assert exc_info.value.status_code == 403

    def test_no_override_allowed(self) -> None:
        """Test that request without override is allowed regardless of permissions."""
        validate_model_provider_override(None, None, set())

    def test_responses_api_format_with_action(self) -> None:
        """Test that Responses API format (provider/model) is allowed with action."""
        validate_model_provider_override(
            "provider1/model1", None, {Action.MODEL_OVERRIDE}
        )

    def test_responses_api_format_without_action(self) -> None:
        """Test that Responses API format (provider/model) is rejected without action."""
        with pytest.raises(HTTPException) as exc_info:
            validate_model_provider_override("provider1/model1", None, set())
        assert exc_info.value.status_code == 403


class TestPrepareInput:
    """Tests for prepare_input function."""

    def test_prepare_input_without_attachments(self) -> None:
        """Test preparing input without attachments."""
        query_request = QueryRequest(
            query="test query"
        )  # pyright: ignore[reportCallIssue]
        result = prepare_input(query_request)
        assert result == "test query"

    def test_prepare_input_with_attachments(self) -> None:
        """Test preparing input with attachments."""
        attachment = Attachment(
            attachment_type="text",
            content="attachment content",
            content_type="text/plain",
        )
        query_request = QueryRequest(
            query="test query", attachments=[attachment]
        )  # pyright: ignore[reportCallIssue]
        result = prepare_input(query_request)
        assert "test query" in result
        assert "[Attachment: text]" in result
        assert "attachment content" in result

    def test_prepare_input_skips_image_attachments(self) -> None:
        """Test that image attachments are excluded from text input."""
        text_attachment = Attachment(
            attachment_type="log",
            content="log output",
            content_type="text/plain",
        )
        image_attachment = Attachment(
            attachment_type="image",
            content=base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 10).decode(),
            content_type="image/jpeg",
        )
        query_request = QueryRequest(
            query="describe this image",
            attachments=[text_attachment, image_attachment],
        )  # pyright: ignore[reportCallIssue]
        result = prepare_input(query_request)
        assert "describe this image" in result
        assert "[Attachment: log]" in result
        assert "log output" in result
        assert result.count("[Attachment:") == 1

    def test_prepare_input_only_image_attachments(self) -> None:
        """Test prepare_input with only image attachments returns just the query."""
        image_attachment = Attachment(
            attachment_type="image",
            content=base64.b64encode(b"\x89PNG" + b"\x00" * 10).decode(),
            content_type="image/png",
        )
        query_request = QueryRequest(
            query="what is in this image",
            attachments=[image_attachment],
        )  # pyright: ignore[reportCallIssue]
        result = prepare_input(query_request)
        assert result == "what is in this image"


class TestBuildMultimodalInput:
    """Tests for build_multimodal_input function."""

    def test_single_image(self) -> None:
        """Test building multimodal input with one image."""
        image_data = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 10).decode()
        image_attachment = Attachment(
            attachment_type="image",
            content=image_data,
            content_type="image/jpeg",
        )
        result = build_multimodal_input("describe this", [image_attachment])
        assert len(result) == 2
        assert result[0] == "describe this"
        assert isinstance(result[1], ImageUrl)
        assert result[1].url == f"data:image/jpeg;base64,{image_data}"

    def test_multiple_images(self) -> None:
        """Test building multimodal input with multiple images."""
        jpeg_data = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 10).decode()
        png_data = base64.b64encode(b"\x89PNG" + b"\x00" * 10).decode()
        attachments = [
            Attachment(
                attachment_type="image",
                content=jpeg_data,
                content_type="image/jpeg",
            ),
            Attachment(
                attachment_type="image",
                content=png_data,
                content_type="image/png",
            ),
        ]
        result = build_multimodal_input("compare these", attachments)
        assert len(result) == 3
        assert result[0] == "compare these"
        assert isinstance(result[1], ImageUrl)
        assert result[1].url == f"data:image/jpeg;base64,{jpeg_data}"
        assert isinstance(result[2], ImageUrl)
        assert result[2].url == f"data:image/png;base64,{png_data}"

    def test_image_url_media_type(self) -> None:
        """Test that ImageUrl has correct media_type set."""
        image_data = base64.b64encode(b"\x89PNG" + b"\x00" * 10).decode()
        attachment = Attachment(
            attachment_type="image",
            content=image_data,
            content_type="image/png",
        )
        result = build_multimodal_input("test", [attachment])
        assert isinstance(result[1], ImageUrl)
        assert result[1].media_type == "image/png"


class TestExtractProviderAndModelFromModelId:
    """Tests for extract_provider_and_model_from_model_id function."""

    def test_extract_with_provider(self) -> None:
        """Test extracting provider and model from full model ID."""
        provider, model = extract_provider_and_model_from_model_id("provider1/model1")
        assert provider == "provider1"
        assert model == "model1"

    def test_extract_without_provider(self) -> None:
        """Test extracting when model ID has no provider."""
        provider, model = extract_provider_and_model_from_model_id("model1")
        assert provider == ""
        assert model == "model1"


class TestHandleKnownApistatusErrors:
    """Tests for handle_known_apistatus_errors function."""

    def test_context_length_exceeded(self) -> None:
        """Test handling context length exceeded error."""
        error = ApiException(
            status=400,
            reason="context_length_exceeded: prompt too long",
        )
        result = handle_known_apistatus_errors(error, "model1")
        assert isinstance(result, PromptTooLongResponse)
        detail = result.model_dump()["detail"]
        assert detail["response"] == "Prompt is too long"
        assert "model1" in detail["cause"]
        assert "context window size" in detail["cause"]

    def test_quota_exceeded(self) -> None:
        """Test handling quota exceeded error."""
        error = ApiException(status=429, reason="Rate limit exceeded")
        result = handle_known_apistatus_errors(error, "model1")
        assert isinstance(result, QuotaExceededResponse)
        detail = result.model_dump()["detail"]
        assert "quota" in detail["response"].lower()

    def test_vertex_429_wrapped_as_500(self) -> None:
        """Test that Vertex AI RESOURCE_EXHAUSTED wrapped as 500 is treated as 429."""
        error = type(
            "APIStatusError",
            (),
            {
                "status_code": 500,
                "message": "RESOURCE_EXHAUSTED: Quota exceeded for model",
            },
        )()
        result = handle_known_apistatus_errors(error, "model1")
        assert isinstance(result, QuotaExceededResponse)
        detail = result.model_dump()["detail"]
        assert "quota" in detail["response"].lower()

    def test_generic_error(self) -> None:
        """Test handling generic error."""
        error = ApiException(status=500, reason="Internal server error")
        result = handle_known_apistatus_errors(error, "model1")
        assert isinstance(result, InternalServerErrorResponse)
        detail = result.model_dump()["detail"]
        assert detail["response"] == "Internal server error"


class TestValidateAttachmentsMetadata:
    """Tests for validate_attachments_metadata function."""

    def test_valid_attachment(self) -> None:
        """Test validation passes for valid attachment."""
        attachment = Attachment(
            attachment_type="log",
            content="content",
            content_type="text/plain",
        )
        validate_attachments_metadata([attachment])

    def test_invalid_attachment_type(self) -> None:
        """Test validation fails for invalid attachment type."""
        attachment = Attachment(
            attachment_type="invalid",
            content="content",
            content_type="text/plain",
        )
        with pytest.raises(HTTPException) as exc_info:
            validate_attachments_metadata([attachment])
        assert exc_info.value.status_code == 422

    def test_invalid_content_type(self) -> None:
        """Test validation fails for invalid content type."""
        # Use valid attachment_type to ensure we hit the content_type check
        attachment = Attachment(
            attachment_type="log",
            content="content",
            content_type="invalid/type",
        )
        with pytest.raises(HTTPException) as exc_info:
            validate_attachments_metadata([attachment])
        assert exc_info.value.status_code == 422
        assert "Invalid attachment content type" in str(exc_info.value.detail)

    def test_valid_image_attachment_jpeg(self) -> None:
        """Test validation passes for JPEG image attachment."""
        image_data = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 10).decode()
        attachment = Attachment(
            attachment_type="image",
            content=image_data,
            content_type="image/jpeg",
        )
        validate_attachments_metadata([attachment])

    def test_valid_image_attachment_png(self) -> None:
        """Test validation passes for PNG image attachment."""
        image_data = base64.b64encode(b"\x89PNG" + b"\x00" * 10).decode()
        attachment = Attachment(
            attachment_type="image",
            content=image_data,
            content_type="image/png",
        )
        validate_attachments_metadata([attachment])


class TestIsTranscriptsEnabled:
    """Tests for is_transcripts_enabled function."""

    def test_transcripts_enabled(self, mocker: MockerFixture) -> None:
        """Test when transcripts are enabled."""
        mocker.patch(
            "utils.query.configuration.user_data_collection_configuration.transcripts_enabled",
            True,
        )
        assert is_transcripts_enabled() is True

    def test_transcripts_disabled(self, mocker: MockerFixture) -> None:
        """Test when transcripts are disabled."""
        mocker.patch(
            "utils.query.configuration.user_data_collection_configuration.transcripts_enabled",
            False,
        )
        assert is_transcripts_enabled() is False


class TestPersistUserConversationDetails:
    """Tests for persist_user_conversation_details function."""

    def test_create_new_conversation(self, mocker: MockerFixture) -> None:
        """Test creating a new conversation."""
        mock_session = mocker.Mock()

        # Mock the UserConversation query
        mock_conv_query = mocker.Mock()
        mock_conv_query.filter_by.return_value.first.return_value = None

        # Mock the max turn number query
        mock_filtered_query = mocker.Mock()
        mock_filtered_query.scalar.return_value = None
        mock_max_query = mocker.Mock()
        mock_max_query.filter_by.return_value = mock_filtered_query

        def query_side_effect(*args: Any) -> Any:
            """Route queries based on the argument type."""
            if args and args[0] is UserConversation:
                return mock_conv_query
            return mock_max_query

        mock_session.query.side_effect = query_side_effect
        mock_session.__enter__ = mocker.Mock(return_value=mock_session)
        mock_session.__exit__ = mocker.Mock(return_value=None)
        mocker.patch("utils.query.get_session", return_value=mock_session)

        persist_user_conversation_details(
            user_id="user1",
            conversation_id="conv1",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
            model_id="model1",
            provider_id="provider1",
            topic_summary="Topic",
            response_id="resp_1",
        )

        mock_session.add.assert_called()
        mock_session.commit.assert_called_once()

    def test_create_new_conversation_redacts_shell_history(
        self, mocker: MockerFixture
    ) -> None:
        """Test <shell_history> blocks are redacted from the stored topic summary."""
        mock_session = mocker.Mock()
        mock_conv_query = mocker.Mock()
        mock_conv_query.filter_by.return_value.first.return_value = None
        mock_max_query = mocker.Mock()
        mock_max_query.filter_by.return_value.scalar.return_value = None

        def query_side_effect(*args: Any) -> Any:
            """Route queries based on the argument type."""
            if args and args[0] is UserConversation:
                return mock_conv_query
            return mock_max_query

        mock_session.query.side_effect = query_side_effect
        mock_session.__enter__ = mocker.Mock(return_value=mock_session)
        mock_session.__exit__ = mocker.Mock(return_value=None)
        mocker.patch("utils.query.get_session", return_value=mock_session)

        persist_user_conversation_details(
            user_id="user1",
            conversation_id="conv1",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
            model_id="model1",
            provider_id="provider1",
            topic_summary="Topic <shell_history>export TOKEN=s3cret</shell_history>",
            response_id="resp_1",
        )

        added = [call.args[0] for call in mock_session.add.call_args_list]
        conversations = [row for row in added if isinstance(row, UserConversation)]
        assert len(conversations) == 1
        assert (
            conversations[0].topic_summary
            == "Topic <shell_history>[REDACTED]</shell_history>"
        )

    def test_update_existing_conversation(self, mocker: MockerFixture) -> None:
        """Test updating an existing conversation."""
        existing_conv = UserConversation(
            id="conv1",
            user_id="user1",
            last_used_model="old_model",
            last_used_provider="old_provider",
            message_count=5,
        )
        mock_session = mocker.Mock()

        # Mock the UserConversation query
        mock_conv_query = mocker.Mock()
        mock_conv_query.filter_by.return_value.first.return_value = existing_conv

        # Mock the max turn number query
        # The query chain is: session.query(func.max(...)).filter_by(...).scalar()
        mock_filtered_query = mocker.Mock()
        mock_filtered_query.scalar.return_value = None
        mock_max_query = mocker.Mock()
        mock_max_query.filter_by.return_value = mock_filtered_query

        def query_side_effect(*args: Any) -> Any:
            """Route queries based on the argument type."""
            if args and args[0] is UserConversation:
                return mock_conv_query
            # func.max(UserTurn.turn_number) doesn't match UserTurn type, falls through
            return mock_max_query

        mock_session.query.side_effect = query_side_effect
        mock_session.__enter__ = mocker.Mock(return_value=mock_session)
        mock_session.__exit__ = mocker.Mock(return_value=None)
        mocker.patch("utils.query.get_session", return_value=mock_session)

        persist_user_conversation_details(
            user_id="user1",
            conversation_id="conv1",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
            model_id="new_model",
            provider_id="new_provider",
            topic_summary=None,
            response_id="resp_1",
        )

        assert existing_conv.last_used_model == "new_model"
        assert existing_conv.last_used_provider == "new_provider"
        assert existing_conv.message_count == 6
        mock_session.commit.assert_called_once()

    def test_create_new_conversation_with_existing_turns(
        self, mocker: MockerFixture
    ) -> None:
        """Test creating a new conversation when there are existing turns."""
        mock_session = mocker.Mock()

        # Mock the UserConversation query
        mock_conv_query = mocker.Mock()
        mock_conv_query.filter_by.return_value.first.return_value = None

        # Mock the max turn number query - return existing turn number
        mock_filtered_query = mocker.Mock()
        mock_filtered_query.scalar.return_value = 5  # Existing max turn number
        mock_max_query = mocker.Mock()
        mock_max_query.filter_by.return_value = mock_filtered_query

        def query_side_effect(*args: Any) -> Any:
            """Route queries based on the argument type."""
            if args and args[0] is UserConversation:
                return mock_conv_query
            # func.max(UserTurn.turn_number) doesn't match UserTurn type, falls through
            return mock_max_query

        mock_session.query.side_effect = query_side_effect
        mock_session.__enter__ = mocker.Mock(return_value=mock_session)
        mock_session.__exit__ = mocker.Mock(return_value=None)
        mocker.patch("utils.query.get_session", return_value=mock_session)

        persist_user_conversation_details(
            user_id="user1",
            conversation_id="conv1",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
            model_id="model1",
            provider_id="provider1",
            topic_summary="Topic",
            response_id="resp_1",
        )

        # Verify that the turn number is incremented correctly
        add_calls = mock_session.add.call_args_list
        assert len(add_calls) == 2  # Conversation and UserTurn

        # Find the UserTurn object in the add calls
        turn_added = None
        for call in add_calls:
            obj = call[0][0]
            if isinstance(obj, UserTurn):
                turn_added = obj
                break

        assert turn_added is not None, "UserTurn should have been added"
        assert (
            turn_added.turn_number == 6
        ), "Turn number should be incremented from 5 to 6"
        mock_session.commit.assert_called_once()


class TestConsumeQueryTokens:
    """Tests for consume_query_tokens function."""

    def test_consume_tokens_success(self, mocker: MockerFixture) -> None:
        """Test successful token consumption."""
        mock_consume = mocker.patch("utils.query.consume_tokens")

        token_usage = TokenCounter(input_tokens=100, output_tokens=50)
        consume_query_tokens(
            user_id="user1",
            model_id="provider1/model1",
            token_usage=token_usage,
        )

        # Verify consume_tokens was called
        mock_consume.assert_called_once()

    def test_consume_tokens_database_error(self, mocker: MockerFixture) -> None:
        """Test token consumption raises HTTPException on database error."""
        mocker.patch(
            "utils.query.consume_tokens", side_effect=sqlite3.Error("DB error")
        )

        token_usage = TokenCounter(input_tokens=100, output_tokens=50)
        with pytest.raises(HTTPException) as exc_info:
            consume_query_tokens(
                user_id="user1",
                model_id="provider1/model1",
                token_usage=token_usage,
            )
        assert exc_info.value.status_code == 500


class TestConsumeSummarizationTokens:
    """Tests for consume_summarization_tokens function."""

    def test_summarization_call_is_charged(self, mocker: MockerFixture) -> None:
        """A call is charged for its input also when it produced no output tokens."""
        mock_consume = mocker.patch("utils.query.consume_tokens")

        consume_summarization_tokens(
            "user1",
            "provider1/model1",
            TokenCounter(input_tokens=640, output_tokens=0, llm_calls=1),
        )

        mock_consume.assert_called_once()
        charged = mock_consume.call_args.kwargs
        assert charged["user_id"] == "user1"
        assert (charged["input_tokens"], charged["output_tokens"]) == (640, 0)
        assert (charged["provider_id"], charged["model_id"]) == (
            "provider1",
            "model1",
        )

    def test_call_without_reported_usage_consumes_nothing(
        self, mocker: MockerFixture
    ) -> None:
        """A call the provider reported no usage for leaves nothing to consume."""
        mock_consume = mocker.patch("utils.query.consume_tokens")

        consume_summarization_tokens(
            "user1", "provider1/model1", TokenCounter(llm_calls=1)
        )

        mock_consume.assert_not_called()


class TestStoreQueryResults:
    """Tests for store_query_results function."""

    def test_store_query_results_success(self, mocker: MockerFixture) -> None:
        """Test successful storage of query results."""
        mocker.patch("utils.query.is_transcripts_enabled", return_value=False)
        mock_persist = mocker.patch("utils.query.persist_user_conversation_details")
        mock_store_cache = mocker.patch("utils.query.store_conversation_into_cache")

        summary = TurnSummary()
        summary.llm_response = "response"
        summary.rag_chunks = []

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]

        store_query_results(
            user_id="user1",
            conversation_id="conv1",
            model="provider1/model1",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
            summary=summary,
            query=query_request.query,
            skip_userid_check=False,
            topic_summary="Topic",
        )

        # Verify functions were called
        mock_persist.assert_called_once()
        mock_store_cache.assert_called_once()

    def test_store_query_results_transcript_error(self, mocker: MockerFixture) -> None:
        """Test storage raises HTTPException on transcript error."""
        mocker.patch("utils.query.is_transcripts_enabled", return_value=True)
        error_response = InternalServerErrorResponse.generic()
        mocker.patch(
            "utils.query.store_transcript",
            side_effect=HTTPException(**error_response.model_dump()),
        )

        summary = TurnSummary()
        summary.llm_response = "response"
        summary.rag_chunks = []

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]

        with pytest.raises(HTTPException) as exc_info:
            store_query_results(
                user_id="user1",
                conversation_id="conv1",
                model="provider1/model1",
                started_at="2024-01-01T00:00:00Z",
                completed_at="2024-01-01T00:00:05Z",
                summary=summary,
                query=query_request.query,
                skip_userid_check=False,
                topic_summary=None,
            )
        assert exc_info.value.status_code == 500

    def test_store_query_results_sqlalchemy_error(self, mocker: MockerFixture) -> None:
        """Test storage raises HTTPException on SQLAlchemy error."""
        mocker.patch("utils.query.is_transcripts_enabled", return_value=False)
        mocker.patch(
            "utils.query.persist_user_conversation_details",
            side_effect=SQLAlchemyError("Database error", None, None),
        )

        summary = TurnSummary()
        summary.llm_response = "response"
        summary.rag_chunks = []

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]

        with pytest.raises(HTTPException) as exc_info:
            store_query_results(
                user_id="user1",
                conversation_id="conv1",
                model="provider1/model1",
                started_at="2024-01-01T00:00:00Z",
                completed_at="2024-01-01T00:00:05Z",
                summary=summary,
                query=query_request.query,
                skip_userid_check=False,
                topic_summary=None,
            )
        assert exc_info.value.status_code == 500

    def test_store_query_results_cache_error(self, mocker: MockerFixture) -> None:
        """Test storage raises HTTPException on cache error."""
        mocker.patch("utils.query.is_transcripts_enabled", return_value=False)
        mocker.patch("utils.query.persist_user_conversation_details")
        mocker.patch(
            "utils.query.store_conversation_into_cache",
            side_effect=CacheError("Cache error"),
        )

        summary = TurnSummary()
        summary.llm_response = "response"
        summary.rag_chunks = []

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]

        with pytest.raises(HTTPException) as exc_info:
            store_query_results(
                user_id="user1",
                conversation_id="conv1",
                model="provider1/model1",
                started_at="2024-01-01T00:00:00Z",
                completed_at="2024-01-01T00:00:05Z",
                summary=summary,
                query=query_request.query,
                skip_userid_check=False,
                topic_summary=None,
            )
        assert exc_info.value.status_code == 500

    def test_store_query_results_value_error(self, mocker: MockerFixture) -> None:
        """Test storage raises HTTPException on ValueError."""
        mocker.patch("utils.query.is_transcripts_enabled", return_value=False)
        mocker.patch("utils.query.persist_user_conversation_details")
        mocker.patch(
            "utils.query.store_conversation_into_cache",
            side_effect=ValueError("Invalid value"),
        )

        summary = TurnSummary()
        summary.llm_response = "response"
        summary.rag_chunks = []

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]

        with pytest.raises(HTTPException) as exc_info:
            store_query_results(
                user_id="user1",
                conversation_id="conv1",
                model="provider1/model1",
                started_at="2024-01-01T00:00:00Z",
                completed_at="2024-01-01T00:00:05Z",
                summary=summary,
                query=query_request.query,
                skip_userid_check=False,
                topic_summary=None,
            )
        assert exc_info.value.status_code == 500

    def test_store_query_results_psycopg2_error(self, mocker: MockerFixture) -> None:
        """Test storage raises HTTPException on psycopg2 error."""
        mocker.patch("utils.query.is_transcripts_enabled", return_value=False)
        mocker.patch("utils.query.persist_user_conversation_details")
        mocker.patch(
            "utils.query.store_conversation_into_cache",
            side_effect=psycopg2.Error("PostgreSQL error"),
        )

        summary = TurnSummary()
        summary.llm_response = "response"
        summary.rag_chunks = []

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]

        with pytest.raises(HTTPException) as exc_info:
            store_query_results(
                user_id="user1",
                conversation_id="conv1",
                model="provider1/model1",
                started_at="2024-01-01T00:00:00Z",
                completed_at="2024-01-01T00:00:05Z",
                summary=summary,
                query=query_request.query,
                skip_userid_check=False,
                topic_summary=None,
            )
        assert exc_info.value.status_code == 500

    def test_store_query_results_sqlite_error(self, mocker: MockerFixture) -> None:
        """Test storage raises HTTPException on sqlite3 error."""
        mocker.patch("utils.query.is_transcripts_enabled", return_value=False)
        mocker.patch("utils.query.persist_user_conversation_details")
        mocker.patch(
            "utils.query.store_conversation_into_cache",
            side_effect=sqlite3.Error("SQLite error"),
        )

        summary = TurnSummary()
        summary.llm_response = "response"
        summary.rag_chunks = []

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]

        with pytest.raises(HTTPException) as exc_info:
            store_query_results(
                user_id="user1",
                conversation_id="conv1",
                model="provider1/model1",
                started_at="2024-01-01T00:00:00Z",
                completed_at="2024-01-01T00:00:05Z",
                summary=summary,
                query=query_request.query,
                skip_userid_check=False,
                topic_summary=None,
            )
        assert exc_info.value.status_code == 500


class TestUpdateConversationTopicSummary:
    """Tests for update_conversation_topic_summary function."""

    def test_redacts_shell_history(self, mocker: MockerFixture) -> None:
        """Test <shell_history> blocks are redacted in the database and cache."""
        existing_conv = UserConversation(
            id="conv1",
            user_id="user1",
            last_used_model="model1",
            last_used_provider="provider1",
        )
        mock_session = mocker.Mock()
        mock_session.query.return_value.filter_by.return_value.first.return_value = (
            existing_conv
        )
        mock_session.__enter__ = mocker.Mock(return_value=mock_session)
        mock_session.__exit__ = mocker.Mock(return_value=None)
        mocker.patch("utils.query.get_session", return_value=mock_session)
        mock_config = mocker.Mock(spec=AppConfig)
        mock_config.conversation_cache = mocker.Mock()
        mock_config.conversation_cache_configuration = mocker.Mock()
        mock_config.conversation_cache_configuration.type = "postgres"
        mocker.patch("utils.query.configuration", mock_config)

        update_conversation_topic_summary(
            "conv1",
            "Topic <shell_history>export TOKEN=s3cret</shell_history>",
            user_id="user1",
        )

        redacted = "Topic <shell_history>[REDACTED]</shell_history>"
        assert existing_conv.topic_summary == redacted
        mock_session.commit.assert_called_once()
        mock_config.conversation_cache.set_topic_summary.assert_called_once_with(
            "user1", "conv1", redacted, False
        )

    def test_missing_conversation_without_user_id(self, mocker: MockerFixture) -> None:
        """Test no commit or cache write happens for an unknown conversation."""
        mock_session = mocker.Mock()
        mock_session.query.return_value.filter_by.return_value.first.return_value = None
        mock_session.__enter__ = mocker.Mock(return_value=mock_session)
        mock_session.__exit__ = mocker.Mock(return_value=None)
        mocker.patch("utils.query.get_session", return_value=mock_session)
        mock_config = mocker.Mock(spec=AppConfig)
        mock_config.conversation_cache = mocker.Mock()
        mocker.patch("utils.query.configuration", mock_config)

        update_conversation_topic_summary("missing", "Topic")

        mock_session.commit.assert_not_called()
        mock_config.conversation_cache.set_topic_summary.assert_not_called()
