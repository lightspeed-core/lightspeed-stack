"""Unit tests for the /v3/conversations REST API endpoints."""

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pytest_mock import MockerFixture

from app.endpoints.conversations_v3 import (
    delete_conversation_endpoint_handler,
    get_conversation_endpoint_handler,
    get_conversations_list_endpoint_handler,
    router,
    update_conversation_endpoint_handler,
)
from app.exceptions.handlers import register_application_exception_handlers
from authorization.resolvers import NoopAccessResolver, NoopRolesResolver
from conversations.display_history.agentic.models.agent_turn import AgentTurn
from conversations.display_history.agentic.models.content import TextContentPart
from conversations.display_history.agentic.models.conversation import (
    Conversation,
    ConversationMetadata,
)
from conversations.display_history.agentic.models.turn_items import MessageTurnItem
from conversations.display_history.errors import (
    ConversationAccessDeniedError,
    ConversationHistoryError,
    ConversationNotFoundError,
    InvalidConversationIdError,
)
from models.api.requests import ConversationUpdateRequest
from models.api.responses.error import ForbiddenResponse, NotFoundResponse
from models.config import Action

MOCK_AUTH = ("mock_user_id", "mock_username", False, "mock_token")
VALID_CONVERSATION_ID = "123e4567-e89b-12d3-a456-426614174000"
INVALID_CONVERSATION_ID = "invalid-id"


@pytest.fixture(name="dummy_request")
def dummy_request_fixture() -> Request:
    """Create a request for direct handler tests."""
    return Request(scope={"type": "http"})


@pytest.fixture(name="configure_v3")
def configure_v3_fixture(mocker: MockerFixture) -> set[Action]:
    """Allow route entry and expose the permissions used inside each handler."""
    actions: set[Action] = set()
    access_resolver = NoopAccessResolver()
    mocker.patch.object(access_resolver, "get_actions", return_value=actions)
    mocker.patch(
        "authorization.middleware.get_authorization_resolvers",
        return_value=(NoopRolesResolver(), access_resolver),
    )
    mocker.patch("app.endpoints.conversations_v3.check_configuration_loaded")
    return actions


@pytest.fixture(name="http_client")
def http_client_fixture() -> Iterator[TestClient]:
    """Mount the v3 router with the application's exception handlers."""
    app = FastAPI()
    app.include_router(router, prefix="/v3")
    register_application_exception_handlers(app)
    with TestClient(app) as client:
        yield client


def sample_metadata() -> ConversationMetadata:
    """Conversation metadata used by list endpoint tests."""
    return ConversationMetadata(
        conversation_id=VALID_CONVERSATION_ID,
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        topic_summary="summary",
    )


def sample_conversation() -> Conversation:
    """Conversation used by get endpoint tests."""
    return Conversation(
        conversation_id=VALID_CONVERSATION_ID,
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        topic_summary="summary",
        chat_history=[],
    )


@pytest.mark.usefixtures("configure_v3")
class TestGetConversationsListEndpoint:
    """Test cases for the GET /v3/conversations endpoint."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("others_allowed", [False, True])
    async def test_successful_retrieval(
        self,
        mocker: MockerFixture,
        dummy_request: Request,
        configure_v3: set[Action],
        others_allowed: bool,
    ) -> None:
        """Forward the caller and cross-user list permission to persistence."""
        if others_allowed:
            configure_v3.add(Action.LIST_OTHERS_CONVERSATIONS)
        list_mock = mocker.patch(
            "app.endpoints.conversations_v3.list_conversations",
            return_value=[sample_metadata()],
        )

        response = await get_conversations_list_endpoint_handler(
            request=dummy_request,
            auth=MOCK_AUTH,
        )

        assert len(response.conversations) == 1
        assert response.conversations[0].conversation_id == VALID_CONVERSATION_ID
        list_mock.assert_called_once_with(MOCK_AUTH[0], others_allowed)

    @pytest.mark.asyncio
    async def test_successful_retrieval_empty_list(
        self, mocker: MockerFixture, dummy_request: Request
    ) -> None:
        """Test successful retrieval of an empty conversation list."""
        mocker.patch(
            "app.endpoints.conversations_v3.list_conversations",
            return_value=[],
        )

        response = await get_conversations_list_endpoint_handler(
            request=dummy_request,
            auth=MOCK_AUTH,
        )

        assert response.conversations == []


@pytest.mark.usefixtures("configure_v3")
class TestGetConversationEndpoint:
    """Test cases for the GET /v3/conversations/{conversation_id} endpoint."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("others_allowed", [False, True])
    async def test_successful_retrieval(
        self,
        mocker: MockerFixture,
        dummy_request: Request,
        configure_v3: set[Action],
        others_allowed: bool,
    ) -> None:
        """Forward the caller and cross-user read permission to persistence."""
        if others_allowed:
            configure_v3.add(Action.READ_OTHERS_CONVERSATIONS)
        get_mock = mocker.patch(
            "app.endpoints.conversations_v3.get_conversation",
            return_value=sample_conversation(),
        )

        response = await get_conversation_endpoint_handler(
            request=dummy_request,
            conversation_id=VALID_CONVERSATION_ID,
            auth=MOCK_AUTH,
        )

        assert response.conversation_id == VALID_CONVERSATION_ID
        assert response.chat_history == []
        get_mock.assert_called_once_with(
            VALID_CONVERSATION_ID, MOCK_AUTH[0], others_allowed
        )

    @pytest.mark.asyncio
    async def test_invalid_conversation_id_format(
        self, mocker: MockerFixture, dummy_request: Request
    ) -> None:
        """Test the endpoint with an invalid conversation ID format."""
        get_mock = mocker.patch("app.endpoints.conversations_v3.get_conversation")

        with pytest.raises(InvalidConversationIdError):
            await get_conversation_endpoint_handler(
                request=dummy_request,
                conversation_id=INVALID_CONVERSATION_ID,
                auth=MOCK_AUTH,
            )

        get_mock.assert_not_called()

    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            pytest.param(
                ConversationAccessDeniedError(VALID_CONVERSATION_ID, MOCK_AUTH[0]),
                ForbiddenResponse.conversation(
                    action="read",
                    resource_id=VALID_CONVERSATION_ID,
                    user_id=MOCK_AUTH[0],
                ),
                id="forbidden",
            ),
            pytest.param(
                ConversationNotFoundError(VALID_CONVERSATION_ID),
                NotFoundResponse(
                    resource="conversation", resource_id=VALID_CONVERSATION_ID
                ),
                id="not-found",
            ),
        ],
    )
    def test_http_error_response(
        self,
        mocker: MockerFixture,
        http_client: TestClient,
        error: ConversationHistoryError,
        expected: ForbiddenResponse | NotFoundResponse,
    ) -> None:
        """Expose persistence errors as structured HTTP responses."""
        mocker.patch(
            "app.endpoints.conversations_v3.get_conversation", side_effect=error
        )

        response = http_client.get(
            f"/v3/conversations/{VALID_CONVERSATION_ID}",
            params={"user_id": MOCK_AUTH[0]},
        )

        assert response.status_code == expected.status_code
        assert response.json() == {"detail": expected.detail.model_dump()}

    def test_http_chat_history(
        self, mocker: MockerFixture, http_client: TestClient
    ) -> None:
        """Serialize a stored turn and its message content in the response."""
        conversation = sample_conversation()
        conversation.turn_count = 1
        conversation.chat_history = [
            AgentTurn(
                id="turn-1",
                status="completed",
                provider="example-provider",
                model="example-model",
                started_at=conversation.created_at,
                completed_at=conversation.created_at,
                context_status="full",
                output=[
                    MessageTurnItem(
                        id="message-1",
                        role="assistant",
                        content=[TextContentPart(text="Hello")],
                    )
                ],
            )
        ]
        mocker.patch(
            "app.endpoints.conversations_v3.get_conversation", return_value=conversation
        )

        response = http_client.get(
            f"/v3/conversations/{VALID_CONVERSATION_ID}",
            params={"user_id": MOCK_AUTH[0]},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["conversation_id"] == VALID_CONVERSATION_ID
        assert body["turn_count"] == 1
        (turn,) = body["chat_history"]
        assert turn["id"] == "turn-1"
        assert turn["output"] == [
            {
                "id": "message-1",
                "kind": "message",
                "role": "assistant",
                "content": [{"type": "text", "text": "Hello"}],
            }
        ]


@pytest.mark.usefixtures("configure_v3")
class TestDeleteConversationEndpoint:
    """Test cases for the DELETE /v3/conversations/{conversation_id} endpoint."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("others_allowed", [False, True])
    async def test_successful_deletion(
        self,
        mocker: MockerFixture,
        dummy_request: Request,
        configure_v3: set[Action],
        others_allowed: bool,
    ) -> None:
        """Forward the caller and cross-user delete permission to persistence."""
        if others_allowed:
            configure_v3.add(Action.DELETE_OTHERS_CONVERSATIONS)
        delete_mock = mocker.patch(
            "app.endpoints.conversations_v3.delete_conversation",
            return_value=True,
        )

        response = await delete_conversation_endpoint_handler(
            request=dummy_request,
            conversation_id=VALID_CONVERSATION_ID,
            auth=MOCK_AUTH,
        )

        assert response.deleted is True
        assert response.conversation_id == VALID_CONVERSATION_ID
        delete_mock.assert_called_once_with(
            VALID_CONVERSATION_ID, MOCK_AUTH[0], others_allowed
        )

    @pytest.mark.asyncio
    async def test_conversation_not_deleted(
        self, mocker: MockerFixture, dummy_request: Request
    ) -> None:
        """Test deletion when the conversation is already missing."""
        mocker.patch(
            "app.endpoints.conversations_v3.delete_conversation",
            return_value=False,
        )

        response = await delete_conversation_endpoint_handler(
            request=dummy_request,
            conversation_id=VALID_CONVERSATION_ID,
            auth=MOCK_AUTH,
        )

        assert response.deleted is False

    @pytest.mark.asyncio
    async def test_invalid_conversation_id_format(
        self, mocker: MockerFixture, dummy_request: Request
    ) -> None:
        """Test the endpoint with an invalid conversation ID format."""
        delete_mock = mocker.patch("app.endpoints.conversations_v3.delete_conversation")

        with pytest.raises(InvalidConversationIdError):
            await delete_conversation_endpoint_handler(
                request=dummy_request,
                conversation_id=INVALID_CONVERSATION_ID,
                auth=MOCK_AUTH,
            )

        delete_mock.assert_not_called()


@pytest.mark.usefixtures("configure_v3")
class TestUpdateConversationEndpoint:
    """Test cases for the PUT /v3/conversations/{conversation_id} endpoint."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("others_allowed", [False, True])
    async def test_successful_update(
        self,
        mocker: MockerFixture,
        dummy_request: Request,
        configure_v3: set[Action],
        others_allowed: bool,
    ) -> None:
        """Forward the topic and cross-user update permission to persistence."""
        if others_allowed:
            configure_v3.add(Action.QUERY_OTHERS_CONVERSATIONS)
        update_mock = mocker.patch(
            "app.endpoints.conversations_v3.update_conversation_topic",
            return_value=True,
        )

        response = await update_conversation_endpoint_handler(
            request=dummy_request,
            conversation_id=VALID_CONVERSATION_ID,
            update_request=ConversationUpdateRequest(topic_summary="new topic"),
            auth=MOCK_AUTH,
        )

        assert response.success is True
        assert response.conversation_id == VALID_CONVERSATION_ID
        assert response.model_dump()["message"] == "Topic summary updated successfully"
        update_mock.assert_called_once_with(
            VALID_CONVERSATION_ID, MOCK_AUTH[0], others_allowed, "new topic"
        )

    @pytest.mark.asyncio
    async def test_conversation_not_updated(
        self, mocker: MockerFixture, dummy_request: Request
    ) -> None:
        """Test update when the conversation row disappears before the update."""
        mocker.patch(
            "app.endpoints.conversations_v3.update_conversation_topic",
            return_value=False,
        )

        response = await update_conversation_endpoint_handler(
            request=dummy_request,
            conversation_id=VALID_CONVERSATION_ID,
            update_request=ConversationUpdateRequest(topic_summary="new topic"),
            auth=MOCK_AUTH,
        )

        assert response.success is False
        assert response.model_dump()["message"] == "Topic summary was not updated"

    @pytest.mark.asyncio
    async def test_invalid_conversation_id_format(
        self, mocker: MockerFixture, dummy_request: Request
    ) -> None:
        """Test the endpoint with an invalid conversation ID format."""
        update_mock = mocker.patch(
            "app.endpoints.conversations_v3.update_conversation_topic"
        )

        with pytest.raises(InvalidConversationIdError):
            await update_conversation_endpoint_handler(
                request=dummy_request,
                conversation_id=INVALID_CONVERSATION_ID,
                update_request=ConversationUpdateRequest(topic_summary="new topic"),
                auth=MOCK_AUTH,
            )

        update_mock.assert_not_called()
