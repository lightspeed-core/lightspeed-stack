# pylint: disable=redefined-outer-name,too-many-lines

"""Unit tests for the /conversations REST API endpoints."""

from datetime import UTC, datetime
from typing import Any, cast

import pytest
from fastapi import HTTPException, status
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import StatusCode
from pydantic import HttpUrl
from pytest_mock import MockerFixture, MockType

from app.endpoints.conversations_v2 import (
    build_conversation_turn_from_cache_entry,
    check_conversation_existence,
    check_valid_conversation_id,
    delete_conversation_endpoint_handler,
    get_conversation_endpoint_handler,
    get_conversations_list_endpoint_handler,
    update_conversation_endpoint_handler,
)
from cache.cache_entry import CacheEntry
from configuration import AppConfig
from conversations.display_history.agentic.models.conversation import (
    ConversationMetadata,
)
from models.api.requests import ConversationUpdateRequest
from models.api.responses.successful import ConversationUpdateResponse
from models.common import ConversationData
from models.common.turn_summary import (
    ReferencedDocument,
    ToolCallSummary,
    ToolResultSummary,
)
from tests.unit.utils.auth_helpers import mock_authorization_resolvers

MOCK_AUTH = ("mock_user_id", "mock_username", False, "mock_token")
VALID_CONVERSATION_ID = "123e4567-e89b-12d3-a456-426614174000"
INVALID_CONVERSATION_ID = "invalid-id"


def _list_request(mocker: MockerFixture) -> MockType:
    """Request mock with empty authorized_actions for list handler tests."""
    request = mocker.Mock()
    request.state.authorized_actions = set()
    return request


def _envelope_metadata(
    conversation_id: str = VALID_CONVERSATION_ID,
) -> ConversationMetadata:
    """Minimal ConversationMetadata for v2 list merge tests."""
    return ConversationMetadata(
        conversation_id=conversation_id,
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        last_turn_at=datetime(2024, 1, 1, 0, 5, tzinfo=UTC),
        turn_count=2,
        last_used_model="gpt-5.6-luna",
        last_used_provider="openai",
        topic_summary="summary",
    )


class TestBuildConversationTurnFromCacheEntry:
    """Test cases for the build_conversation_turn_from_cache_entry utility function."""

    def test_build_turn_without_tool_calls(self) -> None:
        """Test building a turn when no tool calls/results are present."""
        entry = CacheEntry(
            query="query",
            response="response",
            provider="provider",
            model="model",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
            # tool_calls and tool_results are None by default
        )
        turn = build_conversation_turn_from_cache_entry(entry)

        assert turn.tool_calls == []
        assert turn.tool_results == []
        assert turn.provider == "provider"
        assert turn.model == "model"
        assert len(turn.messages) == 2

    def test_build_turn_with_tool_calls(self) -> None:
        """Test building a turn when tool calls and results are present."""
        tool_calls = [
            ToolCallSummary(
                id="call_1",
                name="test_tool",
                args={"arg1": "value1"},
                type="function_call",
            )
        ]
        tool_results = [
            ToolResultSummary(
                id="call_1",
                status="success",
                content="result",
                type="function_call_output",
                round=1,
            )
        ]
        entry = CacheEntry(
            query="query",
            response="response",
            provider="provider",
            model="model",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
            tool_calls=tool_calls,
            tool_results=tool_results,
        )

        turn = build_conversation_turn_from_cache_entry(entry)

        assert turn.provider == "provider"
        assert turn.model == "model"
        assert len(turn.tool_calls) == 1
        assert turn.tool_calls[0].name == "test_tool"
        assert len(turn.tool_results) == 1
        assert turn.tool_results[0].status == "success"

    def test_build_turn_with_referenced_documents(self) -> None:
        """Test that referenced_documents from cache are included in the assistant message."""
        ref_docs = [
            ReferencedDocument(
                doc_url=HttpUrl("https://docs.example.com/page1"),
                doc_title="Page 1",
                source="vs_abc123",
            ),
            ReferencedDocument(
                doc_url=HttpUrl("https://docs.example.com/page2"),
                doc_title="Page 2",
                source="vs_abc123",
            ),
        ]
        entry = CacheEntry(
            query="What is RHDH?",
            response="RHDH is a developer hub.",
            provider="vllm",
            model="llama-3",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
            referenced_documents=ref_docs,
        )

        turn = build_conversation_turn_from_cache_entry(entry)

        assert len(turn.messages) == 2
        user_msg = turn.messages[0]
        assistant_msg = turn.messages[1]

        assert user_msg.type == "user"
        assert user_msg.referenced_documents is None

        assert assistant_msg.type == "assistant"
        assert assistant_msg.referenced_documents is not None
        assert len(assistant_msg.referenced_documents) == 2
        assert (
            str(assistant_msg.referenced_documents[0].doc_url)
            == "https://docs.example.com/page1"
        )
        assert assistant_msg.referenced_documents[0].doc_title == "Page 1"
        assert (
            str(assistant_msg.referenced_documents[1].doc_url)
            == "https://docs.example.com/page2"
        )
        assert assistant_msg.referenced_documents[1].doc_title == "Page 2"

    def test_build_turn_without_referenced_documents(self) -> None:
        """Test that assistant message has no referenced_documents when cache entry has none."""
        entry = CacheEntry(
            query="Hello",
            response="Hi there!",
            provider="openai",
            model="gpt-4",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
        )

        turn = build_conversation_turn_from_cache_entry(entry)

        assert turn.messages[1].type == "assistant"
        assert turn.messages[1].referenced_documents is None

    def test_build_turn_with_empty_referenced_documents(self) -> None:
        """Test assistant message has no referenced_documents when cache has empty list."""
        entry = CacheEntry(
            query="Hello",
            response="Hi there!",
            provider="openai",
            model="gpt-4",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
            referenced_documents=[],
        )

        turn = build_conversation_turn_from_cache_entry(entry)

        assert turn.messages[1].type == "assistant"
        assert turn.messages[1].referenced_documents is None

    def test_build_turn_serialization_excludes_none_referenced_documents(self) -> None:
        """Test that model_dump(exclude_none=True) omits referenced_documents when None."""
        entry = CacheEntry(
            query="Hello",
            response="Hi there!",
            provider="openai",
            model="gpt-4",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
        )

        turn = build_conversation_turn_from_cache_entry(entry)
        dumped = turn.model_dump(exclude_none=True)

        user_msg_dict = dumped["messages"][0]
        assistant_msg_dict = dumped["messages"][1]
        assert "referenced_documents" not in user_msg_dict
        assert "referenced_documents" not in assistant_msg_dict

    def test_build_turn_serialization_includes_referenced_documents(self) -> None:
        """Test that model_dump(exclude_none=True) includes referenced_documents when present."""
        ref_docs = [
            ReferencedDocument(
                doc_url=HttpUrl("https://docs.example.com/page1"),
                doc_title="Page 1",
            ),
        ]
        entry = CacheEntry(
            query="What is RHDH?",
            response="RHDH is a developer hub.",
            provider="vllm",
            model="llama-3",
            started_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:05Z",
            referenced_documents=ref_docs,
        )

        turn = build_conversation_turn_from_cache_entry(entry)
        dumped = turn.model_dump(exclude_none=True)

        user_msg_dict = dumped["messages"][0]
        assistant_msg_dict = dumped["messages"][1]
        assert "referenced_documents" not in user_msg_dict
        assert "referenced_documents" in assistant_msg_dict
        assert len(assistant_msg_dict["referenced_documents"]) == 1
        assert assistant_msg_dict["referenced_documents"][0]["doc_title"] == "Page 1"


@pytest.fixture
def mock_configuration(mocker: MockerFixture) -> MockType:
    """Mock configuration with conversation cache.

    Create a mocked configuration object with a mocked `conversation_cache` attribute.

    Parameters:
    ----------
        mocker (pytest.MockFixture): The pytest-mock fixture used to create mocks.

    Returns:
    -------
        Mock: A mock configuration object whose `conversation_cache` attribute is a mock.

    """
    mock_config = mocker.Mock()
    mock_cache = mocker.Mock()
    mock_config.conversation_cache = mock_cache
    return mock_config


class TestCheckValidConversationId:
    """Test cases for the check_valid_conversation_id function."""

    def test_valid_conversation_id(self, mocker: MockerFixture) -> None:
        """Test with a valid conversation ID."""
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        # Should not raise an exception
        check_valid_conversation_id(VALID_CONVERSATION_ID)

    def test_invalid_conversation_id(self, mocker: MockerFixture) -> None:
        """Test with an invalid conversation ID."""
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=False)

        with pytest.raises(HTTPException) as exc_info:
            check_valid_conversation_id(INVALID_CONVERSATION_ID)

        assert exc_info.value.status_code == status.HTTP_400_BAD_REQUEST
        detail = exc_info.value.detail
        assert isinstance(detail, dict)
        response = detail["response"]  # pyright: ignore[reportArgumentType]
        assert "Invalid conversation ID format" in response


class TestCheckConversationExistence:
    """Test cases for the check_conversation_existence function."""

    def test_conversation_exists(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test when conversation exists."""
        mock_configuration.conversation_cache.list.return_value = [
            mocker.Mock(conversation_id=VALID_CONVERSATION_ID)
        ]
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)

        # Should not raise an exception
        check_conversation_existence("user_id", VALID_CONVERSATION_ID)

    def test_conversation_not_exists(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test when conversation does not exist."""
        mock_configuration.conversation_cache.list.return_value = []
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)

        with pytest.raises(HTTPException) as exc_info:
            check_conversation_existence("user_id", VALID_CONVERSATION_ID)

        assert exc_info.value.status_code == status.HTTP_404_NOT_FOUND
        detail = exc_info.value.detail
        assert isinstance(detail, dict)
        response = detail["response"]  # pyright: ignore[reportArgumentType]
        assert "Conversation not found" in response

    def test_conversation_cache_type_none(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test when conversation_cache_configuration.type is None."""
        mock_cache_config = mocker.Mock()
        mock_cache_config.type = None
        mock_configuration.conversation_cache_configuration = mock_cache_config
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)

        # Should return early without raising an exception or calling list
        check_conversation_existence("user_id", VALID_CONVERSATION_ID)

        # Verify that conversation_cache.list was not called
        mock_configuration.conversation_cache.list.assert_not_called()


class TestGetConversationsListEndpoint:
    """Test cases for the GET /conversations endpoint."""

    @pytest.mark.asyncio
    async def test_configuration_not_loaded(self, mocker: MockerFixture) -> None:
        """Test the endpoint when configuration is not loaded."""
        mock_authorization_resolvers(mocker)
        mock_config = AppConfig()
        mock_config._configuration = None  # pylint: disable=protected-access
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_config)

        with pytest.raises(HTTPException) as exc_info:
            await get_conversations_list_endpoint_handler(
                request=_list_request(mocker),
                auth=MOCK_AUTH,
            )

        assert exc_info.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR

    @pytest.mark.asyncio
    async def test_conversation_cache_not_configured(
        self, mocker: MockerFixture
    ) -> None:
        """Test the list endpoint when conversation cache is not configured."""
        mock_authorization_resolvers(mocker)
        mock_config = mocker.Mock()
        mock_config.conversation_cache_configuration = mocker.Mock()
        mock_config.conversation_cache_configuration.type = None
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_config)

        with pytest.raises(HTTPException) as exc_info:
            await get_conversations_list_endpoint_handler(
                request=_list_request(mocker),
                auth=MOCK_AUTH,
            )

        assert exc_info.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
        detail = exc_info.value.detail
        assert isinstance(detail, dict)
        detail_dict = cast("dict[str, Any]", detail)
        response_text = detail_dict.get("response", "")
        assert "Conversation cache not configured" in response_text

    @pytest.mark.asyncio
    async def test_successful_retrieval(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test successful retrieval of conversation list."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch(
            "app.endpoints.conversations_v2.list_user_conversations",
            return_value=[_envelope_metadata()],
        )

        timestamp = 1704067200.0
        mock_configuration.conversation_cache.list.return_value = [
            ConversationData(
                conversation_id=VALID_CONVERSATION_ID,
                topic_summary="summary",
                last_message_timestamp=timestamp,
            )
        ]

        response = await get_conversations_list_endpoint_handler(
            request=_list_request(mocker),
            auth=MOCK_AUTH,
        )

        assert response is not None
        assert len(response.conversations) == 1
        assert response.conversations[0].conversation_id == VALID_CONVERSATION_ID
        assert response.conversations[0].last_message_timestamp == timestamp

    @pytest.mark.asyncio
    async def test_successful_retrieval_empty_list(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test successful retrieval of an empty conversation list."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch(
            "app.endpoints.conversations_v2.list_user_conversations",
            return_value=[],
        )
        mock_configuration.conversation_cache.list.return_value = []

        response = await get_conversations_list_endpoint_handler(
            request=_list_request(mocker),
            auth=MOCK_AUTH,
        )

        assert response is not None
        assert len(response.conversations) == 0

    @pytest.mark.asyncio
    async def test_with_skip_userid_check(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test the endpoint with skip_userid_check flag.

        Verify the conversations list handler forwards the skip_userid_check
        flag from the auth tuple to the conversation cache.

        Sets up a mocked configuration and auth tuple with the skip flag set to
        True, invokes the handler, and asserts that `conversation_cache.list`
        is called with the user ID and `True`.
        """
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch(
            "app.endpoints.conversations_v2.list_user_conversations",
            return_value=[],
        )
        mock_configuration.conversation_cache.list.return_value = []
        mock_auth_with_skip = ("mock_user_id", "mock_username", True, "mock_token")

        await get_conversations_list_endpoint_handler(
            request=_list_request(mocker),
            auth=mock_auth_with_skip,
        )

        mock_configuration.conversation_cache.list.assert_called_once_with(
            "mock_user_id", True
        )


class TestGetConversationEndpoint:
    """Test cases for the GET /conversations/{conversation_id} endpoint."""

    @pytest.mark.asyncio
    async def test_configuration_not_loaded(self, mocker: MockerFixture) -> None:
        """Test the endpoint when configuration is not loaded."""
        mock_authorization_resolvers(mocker)
        mock_config = AppConfig()
        mock_config._configuration = None  # pylint: disable=protected-access
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_config)

        with pytest.raises(HTTPException) as exc_info:
            await get_conversation_endpoint_handler(
                request=mocker.Mock(),
                conversation_id=VALID_CONVERSATION_ID,
                auth=MOCK_AUTH,
            )

        assert exc_info.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR

    @pytest.mark.asyncio
    async def test_invalid_conversation_id_format(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test the endpoint with an invalid conversation ID format."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=False)

        with pytest.raises(HTTPException) as exc_info:
            await get_conversation_endpoint_handler(
                request=mocker.Mock(),
                conversation_id=INVALID_CONVERSATION_ID,
                auth=MOCK_AUTH,
            )

        assert exc_info.value.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.asyncio
    async def test_conversation_cache_not_configured(
        self, mocker: MockerFixture
    ) -> None:
        """Test the endpoint when conversation cache is not configured.

        Verify the conversation GET endpoint raises an HTTP 500 error when the
        conversation cache is not configured.

        Patches the application configuration so
        `conversation_cache_configuration.type` is None and ensures
        `check_suid` returns True, then calls
        `get_conversation_endpoint_handler` and asserts that it raises an
        `HTTPException` with status code 500 and a response detail containing
        "Conversation cache not configured".
        """
        mock_authorization_resolvers(mocker)
        mock_config = mocker.Mock()
        mock_config.conversation_cache_configuration = mocker.Mock()
        mock_config.conversation_cache_configuration.type = None
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_config)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)

        with pytest.raises(HTTPException) as exc_info:
            await get_conversation_endpoint_handler(
                request=mocker.Mock(),
                conversation_id=VALID_CONVERSATION_ID,
                auth=MOCK_AUTH,
            )

        assert exc_info.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
        detail = exc_info.value.detail
        assert isinstance(detail, dict)
        detail_dict = cast("dict[str, Any]", detail)
        response_text = detail_dict.get("response", "")
        assert "Conversation cache not configured" in response_text

    @pytest.mark.asyncio
    async def test_conversation_not_found(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test the endpoint when conversation does not exist."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.list.return_value = []

        with pytest.raises(HTTPException) as exc_info:
            await get_conversation_endpoint_handler(
                request=mocker.Mock(),
                conversation_id=VALID_CONVERSATION_ID,
                auth=MOCK_AUTH,
            )

        assert exc_info.value.status_code == status.HTTP_404_NOT_FOUND

    @pytest.mark.asyncio
    async def test_successful_retrieval(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test successful retrieval of a conversation."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.list.return_value = [
            mocker.Mock(conversation_id=VALID_CONVERSATION_ID)
        ]
        mock_configuration.conversation_cache.get.return_value = [
            CacheEntry(
                query="query",
                response="response",
                provider="provider",
                model="model",
                started_at="2024-01-01T00:00:00Z",
                completed_at="2024-01-01T00:00:05Z",
            )
        ]

        response = await get_conversation_endpoint_handler(
            request=mocker.Mock(),
            conversation_id=VALID_CONVERSATION_ID,
            auth=MOCK_AUTH,
        )

        assert response is not None
        assert response.conversation_id == VALID_CONVERSATION_ID
        assert len(response.chat_history) == 1
        assert response.chat_history[0].messages[0].content == "query"

    @pytest.mark.asyncio
    async def test_successful_retrieval_includes_referenced_documents(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test that GET conversation includes referenced_documents in assistant messages."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        ref_docs = [
            ReferencedDocument(
                doc_url=HttpUrl("https://docs.example.com/intro"),
                doc_title="Introduction",
                source="vs_abc123",
            ),
            ReferencedDocument(
                doc_url=HttpUrl("https://docs.example.com/guide"),
                doc_title="User Guide",
                source="vs_abc123",
            ),
        ]
        mock_configuration.conversation_cache.list.return_value = [
            mocker.Mock(conversation_id=VALID_CONVERSATION_ID)
        ]
        mock_configuration.conversation_cache.get.return_value = [
            CacheEntry(
                query="What is RHDH?",
                response="RHDH is a developer hub.",
                provider="vllm",
                model="llama-3",
                started_at="2024-01-01T00:00:00Z",
                completed_at="2024-01-01T00:00:05Z",
                referenced_documents=ref_docs,
            )
        ]

        response = await get_conversation_endpoint_handler(
            request=mocker.Mock(),
            conversation_id=VALID_CONVERSATION_ID,
            auth=MOCK_AUTH,
        )

        assert response is not None
        assert len(response.chat_history) == 1
        turn = response.chat_history[0]

        user_msg = turn.messages[0]
        assert user_msg.type == "user"
        assert user_msg.referenced_documents is None

        assistant_msg = turn.messages[1]
        assert assistant_msg.type == "assistant"
        assert assistant_msg.referenced_documents is not None
        assert len(assistant_msg.referenced_documents) == 2
        assert assistant_msg.referenced_documents[0].doc_title == "Introduction"
        assert assistant_msg.referenced_documents[1].doc_title == "User Guide"

    @pytest.mark.asyncio
    async def test_successful_retrieval_without_referenced_documents(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test that GET conversation works when cache entry has no referenced_documents."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.list.return_value = [
            mocker.Mock(conversation_id=VALID_CONVERSATION_ID)
        ]
        mock_configuration.conversation_cache.get.return_value = [
            CacheEntry(
                query="Hello",
                response="Hi there!",
                provider="openai",
                model="gpt-4",
                started_at="2024-01-01T00:00:00Z",
                completed_at="2024-01-01T00:00:05Z",
            )
        ]

        response = await get_conversation_endpoint_handler(
            request=mocker.Mock(),
            conversation_id=VALID_CONVERSATION_ID,
            auth=MOCK_AUTH,
        )

        assert response is not None
        turn = response.chat_history[0]
        assert turn.messages[1].type == "assistant"
        assert turn.messages[1].referenced_documents is None

    @pytest.mark.asyncio
    async def test_with_skip_userid_check(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test the endpoint with skip_userid_check flag."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.list.return_value = [
            mocker.Mock(conversation_id=VALID_CONVERSATION_ID)
        ]
        mock_configuration.conversation_cache.get.return_value = [
            CacheEntry(
                query="query",
                response="response",
                provider="provider",
                model="model",
                started_at="2024-01-01T00:00:00Z",
                completed_at="2024-01-01T00:00:05Z",
            )
        ]
        mock_auth_with_skip = ("mock_user_id", "mock_username", True, "mock_token")

        await get_conversation_endpoint_handler(
            request=mocker.Mock(),
            conversation_id=VALID_CONVERSATION_ID,
            auth=mock_auth_with_skip,
        )

        mock_configuration.conversation_cache.get.assert_called_once_with(
            "mock_user_id", VALID_CONVERSATION_ID, True
        )


class TestDeleteConversationEndpoint:
    """Test cases for the DELETE /conversations/{conversation_id} endpoint."""

    @pytest.mark.asyncio
    async def test_configuration_not_loaded(self, mocker: MockerFixture) -> None:
        """Test the endpoint when configuration is not loaded."""
        mock_authorization_resolvers(mocker)
        mock_config = AppConfig()
        mock_config._configuration = None  # pylint: disable=protected-access
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_config)

        with pytest.raises(HTTPException) as exc_info:
            await delete_conversation_endpoint_handler(
                request=mocker.Mock(),
                conversation_id=VALID_CONVERSATION_ID,
                auth=MOCK_AUTH,
            )

        assert exc_info.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR

    @pytest.mark.asyncio
    async def test_invalid_conversation_id_format(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test the endpoint with an invalid conversation ID format."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=False)

        with pytest.raises(HTTPException) as exc_info:
            await delete_conversation_endpoint_handler(
                request=mocker.Mock(),
                conversation_id=INVALID_CONVERSATION_ID,
                auth=MOCK_AUTH,
            )

        assert exc_info.value.status_code == status.HTTP_400_BAD_REQUEST

    @pytest.mark.asyncio
    async def test_conversation_cache_not_configured(
        self, mocker: MockerFixture
    ) -> None:
        """Test the endpoint when conversation cache is not configured."""
        mock_authorization_resolvers(mocker)
        mock_config = mocker.Mock()
        mock_config.conversation_cache_configuration = mocker.Mock()
        mock_config.conversation_cache_configuration.type = None
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_config)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)

        with pytest.raises(HTTPException) as exc_info:
            await delete_conversation_endpoint_handler(
                request=mocker.Mock(),
                conversation_id=VALID_CONVERSATION_ID,
                auth=MOCK_AUTH,
            )

        assert exc_info.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
        detail = exc_info.value.detail
        assert isinstance(detail, dict)
        detail_dict = cast("dict[str, Any]", detail)
        response_text = detail_dict.get("response", "")
        assert "Conversation cache not configured" in response_text

    @pytest.mark.asyncio
    async def test_successful_deletion(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test successful deletion of a conversation."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.delete.return_value = True

        response = await delete_conversation_endpoint_handler(
            request=mocker.Mock(),
            conversation_id=VALID_CONVERSATION_ID,
            auth=MOCK_AUTH,
        )

        assert response is not None
        assert response.conversation_id == VALID_CONVERSATION_ID
        assert response.deleted is True
        assert response.response == "Conversation deleted successfully"

    @pytest.mark.asyncio
    async def test_unsuccessful_deletion(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test unsuccessful deletion when delete returns False."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.delete.return_value = False

        response = await delete_conversation_endpoint_handler(
            request=mocker.Mock(),
            conversation_id=VALID_CONVERSATION_ID,
            auth=MOCK_AUTH,
        )

        assert response is not None
        assert response.conversation_id == VALID_CONVERSATION_ID
        assert response.deleted is False
        assert response.response == "Conversation not found"

    @pytest.mark.asyncio
    async def test_with_skip_userid_check(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test the endpoint with skip_userid_check flag.

        Verifies that providing an auth tuple with the skip-userid flag set
        causes the conversation delete handler to call the cache delete method
        with the skip flag.

        This test patches configuration and SUID validation, supplies an auth
        tuple where the third element is True, invokes
        delete_conversation_endpoint_handler, and asserts the cache.delete was
        called with (user_id, conversation_id, True).
        """
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.delete.return_value = True
        mock_auth_with_skip = ("mock_user_id", "mock_username", True, "mock_token")

        await delete_conversation_endpoint_handler(
            request=mocker.Mock(),
            conversation_id=VALID_CONVERSATION_ID,
            auth=mock_auth_with_skip,
        )

        mock_configuration.conversation_cache.delete.assert_called_once_with(
            "mock_user_id", VALID_CONVERSATION_ID, True
        )


class TestUpdateConversationEndpoint:
    """Test cases for the PUT /conversations/{conversation_id} endpoint."""

    @pytest.mark.asyncio
    async def test_configuration_not_loaded(self, mocker: MockerFixture) -> None:
        """Test the endpoint when configuration is not loaded."""
        mock_authorization_resolvers(mocker)
        mock_config = AppConfig()
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_config)

        update_request = ConversationUpdateRequest(topic_summary="New topic summary")

        with pytest.raises(HTTPException) as exc_info:
            await update_conversation_endpoint_handler(
                conversation_id=VALID_CONVERSATION_ID,
                update_request=update_request,
                auth=MOCK_AUTH,
            )

        assert exc_info.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
        detail = exc_info.value.detail
        assert isinstance(detail, dict)
        response = detail["response"]  # pyright: ignore[reportArgumentType]
        assert "Configuration is not loaded" in response

    @pytest.mark.asyncio
    async def test_invalid_conversation_id_format(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test the endpoint with an invalid conversation ID format."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=False)

        update_request = ConversationUpdateRequest(topic_summary="New topic summary")

        with pytest.raises(HTTPException) as exc_info:
            await update_conversation_endpoint_handler(
                conversation_id=INVALID_CONVERSATION_ID,
                update_request=update_request,
                auth=MOCK_AUTH,
            )

        assert exc_info.value.status_code == status.HTTP_400_BAD_REQUEST
        detail = exc_info.value.detail
        assert isinstance(detail, dict)
        response = detail["response"]  # pyright: ignore[reportArgumentType]
        assert "Invalid conversation ID format" in response

    @pytest.mark.asyncio
    async def test_conversation_cache_not_configured(
        self, mocker: MockerFixture
    ) -> None:
        """Test the endpoint when conversation cache is not configured."""
        mock_authorization_resolvers(mocker)
        mock_config = mocker.Mock()
        mock_config.conversation_cache_configuration = mocker.Mock()
        mock_config.conversation_cache_configuration.type = None
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_config)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)

        update_request = ConversationUpdateRequest(topic_summary="New topic summary")

        with pytest.raises(HTTPException) as exc_info:
            await update_conversation_endpoint_handler(
                conversation_id=VALID_CONVERSATION_ID,
                update_request=update_request,
                auth=MOCK_AUTH,
            )

        assert exc_info.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
        detail = exc_info.value.detail
        assert isinstance(detail, dict)
        detail_dict = cast("dict[str, Any]", detail)
        response_text = detail_dict.get("response", "")
        assert "Conversation cache not configured" in response_text

    @pytest.mark.asyncio
    async def test_conversation_not_found(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test the endpoint when conversation does not exist."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.list.return_value = []

        update_request = ConversationUpdateRequest(topic_summary="New topic summary")

        with pytest.raises(HTTPException) as exc_info:
            await update_conversation_endpoint_handler(
                conversation_id=VALID_CONVERSATION_ID,
                update_request=update_request,
                auth=MOCK_AUTH,
            )

        assert exc_info.value.status_code == status.HTTP_404_NOT_FOUND
        detail = exc_info.value.detail
        assert isinstance(detail, dict)
        response = detail["response"]  # pyright: ignore[reportArgumentType]
        assert "Conversation not found" in response

    @pytest.mark.asyncio
    async def test_successful_update(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test successful topic summary update."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.list.return_value = [
            mocker.Mock(conversation_id=VALID_CONVERSATION_ID)
        ]

        update_request = ConversationUpdateRequest(topic_summary="New topic summary")

        response = await update_conversation_endpoint_handler(
            conversation_id=VALID_CONVERSATION_ID,
            update_request=update_request,
            auth=MOCK_AUTH,
        )

        assert isinstance(response, ConversationUpdateResponse)
        assert response.conversation_id == VALID_CONVERSATION_ID
        assert response.success is True
        assert response.model_dump()["message"] == "Topic summary updated successfully"

        # Verify that set_topic_summary was called
        mock_configuration.conversation_cache.set_topic_summary.assert_called_once_with(
            "mock_user_id", VALID_CONVERSATION_ID, "New topic summary", False
        )

    @pytest.mark.asyncio
    async def test_with_skip_userid_check(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test the endpoint with skip_userid_check flag."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.list.return_value = [
            mocker.Mock(conversation_id=VALID_CONVERSATION_ID)
        ]
        mock_auth_with_skip = ("mock_user_id", "mock_username", True, "mock_token")
        update_request = ConversationUpdateRequest(topic_summary="New topic summary")

        await update_conversation_endpoint_handler(
            conversation_id=VALID_CONVERSATION_ID,
            update_request=update_request,
            auth=mock_auth_with_skip,
        )

        mock_configuration.conversation_cache.set_topic_summary.assert_called_once_with(
            "mock_user_id", VALID_CONVERSATION_ID, "New topic summary", True
        )

    @pytest.mark.asyncio
    async def test_update_redacts_shell_history(
        self, mocker: MockerFixture, mock_configuration: MockType
    ) -> None:
        """Test <shell_history> blocks are redacted before the summary is cached."""
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.list.return_value = [
            mocker.Mock(conversation_id=VALID_CONVERSATION_ID)
        ]
        update_request = ConversationUpdateRequest(
            topic_summary="Topic <shell_history>export TOKEN=s3cret</shell_history>"
        )

        await update_conversation_endpoint_handler(
            conversation_id=VALID_CONVERSATION_ID,
            update_request=update_request,
            auth=MOCK_AUTH,
        )

        mock_configuration.conversation_cache.set_topic_summary.assert_called_once_with(
            "mock_user_id",
            VALID_CONVERSATION_ID,
            "Topic <shell_history>[REDACTED]</shell_history>",
            False,
        )


class TestConversationsV2Otel:
    """OTEL instrumentation tests for conversations v2 endpoints."""

    @pytest.mark.asyncio
    async def test_list_span_on_success(
        self,
        mocker: MockerFixture,
        mock_configuration: MockType,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that listing conversations emits a span with count."""
        tracer, exporter = otel
        mocker.patch("app.endpoints.conversations_v2.tracer", tracer)
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        other_id = "456e7890-e12b-34d5-a678-901234567890"
        mocker.patch(
            "app.endpoints.conversations_v2.list_user_conversations",
            return_value=[
                _envelope_metadata(),
                _envelope_metadata(other_id),
            ],
        )
        mock_configuration.conversation_cache.list.return_value = [
            ConversationData(
                conversation_id=VALID_CONVERSATION_ID,
                topic_summary="summary1",
                last_message_timestamp=1704067200.0,
            ),
            ConversationData(
                conversation_id=other_id,
                topic_summary="summary2",
                last_message_timestamp=1704067201.0,
            ),
        ]

        await get_conversations_list_endpoint_handler(
            request=_list_request(mocker), auth=MOCK_AUTH
        )

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        span = spans[0]
        assert span.name == "conversations_v2.list"
        attributes = span.attributes
        assert attributes is not None
        assert attributes["conversations.count"] == 2

    @pytest.mark.asyncio
    async def test_list_span_records_error(
        self,
        mocker: MockerFixture,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that the list span records an error when config is not loaded."""
        tracer, exporter = otel
        mocker.patch("app.endpoints.conversations_v2.tracer", tracer)
        mock_authorization_resolvers(mocker)

        mock_config = AppConfig()
        mock_config._configuration = None  # pylint: disable=protected-access
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_config)

        with pytest.raises(HTTPException):
            await get_conversations_list_endpoint_handler(
                request=mocker.Mock(), auth=MOCK_AUTH
            )

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        assert spans[0].name == "conversations_v2.list"
        assert spans[0].status.status_code == StatusCode.ERROR

    @pytest.mark.asyncio
    async def test_get_span_on_success(
        self,
        mocker: MockerFixture,
        mock_configuration: MockType,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that getting a conversation emits a span with turn count."""
        tracer, exporter = otel
        mocker.patch("app.endpoints.conversations_v2.tracer", tracer)
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.list.return_value = [
            mocker.Mock(conversation_id=VALID_CONVERSATION_ID)
        ]
        mock_configuration.conversation_cache.get.return_value = [
            CacheEntry(
                query="q1",
                response="r1",
                provider="p",
                model="m",
                started_at="2024-01-01T00:00:00Z",
                completed_at="2024-01-01T00:00:05Z",
            ),
            CacheEntry(
                query="q2",
                response="r2",
                provider="p",
                model="m",
                started_at="2024-01-01T00:00:06Z",
                completed_at="2024-01-01T00:00:10Z",
            ),
        ]

        await get_conversation_endpoint_handler(
            request=mocker.Mock(),
            conversation_id=VALID_CONVERSATION_ID,
            auth=MOCK_AUTH,
        )

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        span = spans[0]
        assert span.name == "conversations_v2.get"
        attributes = span.attributes
        assert attributes is not None
        assert attributes["conversations.found"] is True
        assert attributes["conversations.turns.count"] == 2

    @pytest.mark.asyncio
    async def test_get_span_records_error_on_not_found(
        self,
        mocker: MockerFixture,
        mock_configuration: MockType,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that the get span records an error when conversation not found."""
        tracer, exporter = otel
        mocker.patch("app.endpoints.conversations_v2.tracer", tracer)
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.list.return_value = []

        with pytest.raises(HTTPException):
            await get_conversation_endpoint_handler(
                request=mocker.Mock(),
                conversation_id=VALID_CONVERSATION_ID,
                auth=MOCK_AUTH,
            )

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        assert spans[0].name == "conversations_v2.get"
        assert spans[0].status.status_code == StatusCode.ERROR

    @pytest.mark.asyncio
    async def test_delete_span_on_success(
        self,
        mocker: MockerFixture,
        mock_configuration: MockType,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that deleting a conversation emits a span with deleted flag."""
        tracer, exporter = otel
        mocker.patch("app.endpoints.conversations_v2.tracer", tracer)
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.delete.return_value = True

        await delete_conversation_endpoint_handler(
            request=mocker.Mock(),
            conversation_id=VALID_CONVERSATION_ID,
            auth=MOCK_AUTH,
        )

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        span = spans[0]
        assert span.name == "conversations_v2.delete"
        attributes = span.attributes
        assert attributes is not None
        assert attributes["conversations.deleted"] is True

    @pytest.mark.asyncio
    async def test_delete_span_records_error(
        self,
        mocker: MockerFixture,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that the delete span records an error when config is not loaded."""
        tracer, exporter = otel
        mocker.patch("app.endpoints.conversations_v2.tracer", tracer)
        mock_authorization_resolvers(mocker)

        mock_config = AppConfig()
        mock_config._configuration = None  # pylint: disable=protected-access
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_config)

        with pytest.raises(HTTPException):
            await delete_conversation_endpoint_handler(
                request=mocker.Mock(),
                conversation_id=VALID_CONVERSATION_ID,
                auth=MOCK_AUTH,
            )

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        assert spans[0].name == "conversations_v2.delete"
        assert spans[0].status.status_code == StatusCode.ERROR

    @pytest.mark.asyncio
    async def test_update_span_on_success(
        self,
        mocker: MockerFixture,
        mock_configuration: MockType,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that updating a conversation emits a span with updated flag."""
        tracer, exporter = otel
        mocker.patch("app.endpoints.conversations_v2.tracer", tracer)
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.list.return_value = [
            mocker.Mock(conversation_id=VALID_CONVERSATION_ID)
        ]

        update_request = ConversationUpdateRequest(topic_summary="New summary")

        await update_conversation_endpoint_handler(
            conversation_id=VALID_CONVERSATION_ID,
            update_request=update_request,
            auth=MOCK_AUTH,
        )

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        span = spans[0]
        assert span.name == "conversations_v2.update"
        attributes = span.attributes
        assert attributes is not None
        assert attributes["conversations.updated"] is True

    @pytest.mark.asyncio
    async def test_update_span_records_error_on_not_found(
        self,
        mocker: MockerFixture,
        mock_configuration: MockType,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that the update span records an error when conversation not found."""
        tracer, exporter = otel
        mocker.patch("app.endpoints.conversations_v2.tracer", tracer)
        mock_authorization_resolvers(mocker)
        mocker.patch("app.endpoints.conversations_v2.configuration", mock_configuration)
        mocker.patch("app.endpoints.conversations_v2.check_suid", return_value=True)
        mock_configuration.conversation_cache.list.return_value = []

        update_request = ConversationUpdateRequest(topic_summary="New summary")

        with pytest.raises(HTTPException):
            await update_conversation_endpoint_handler(
                conversation_id=VALID_CONVERSATION_ID,
                update_request=update_request,
                auth=MOCK_AUTH,
            )

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        assert spans[0].name == "conversations_v2.update"
        assert spans[0].status.status_code == StatusCode.ERROR
