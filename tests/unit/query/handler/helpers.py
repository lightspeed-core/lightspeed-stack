"""Shared builders for query handler tests."""

from datetime import UTC, datetime
from typing import Any, Optional

from opentelemetry import trace
from starlette.requests import Request

from agent.types.settings.agent import AgentSettings
from agent.types.settings.knowledge import KnowledgeSettings, KnowledgeSourceSettings
from authentication.interface import AuthTuple
from constants import ENDPOINT_PATH_QUERY, MEDIA_TYPE_JSON
from conversations.agent_history.models import ResolvedAgentRun
from models.api.requests import QueryRequest
from query.handler.types import PreparedQueryRun

MOCK_AUTH: AuthTuple = ("mock_user_id", "mock_username", False, "mock_token")
TEST_CONVERSATION_UUID = "c5260aec-4d82-4370-9fdf-05cf908b3f16"


def query_request(query: str = "hello", /, **kwargs: Any) -> QueryRequest:
    """Build a QueryRequest for tests (Pydantic optional fields confuse pyright)."""
    return QueryRequest(query=query, **kwargs)  # pyright: ignore[reportCallIssue]


def http_request(headers: Optional[dict[str, str]] = None) -> Request:
    """Build a minimal ASGI request with optional headers."""
    encoded = [
        (key.lower().encode(), value.encode()) for key, value in (headers or {}).items()
    ]
    request = Request(scope={"type": "http", "headers": encoded})
    request.state.authorized_actions = set()
    return request


def make_prepared(  # pylint: disable=too-many-arguments
    *,
    query: str = "hello",
    conversation_id: Optional[str] = TEST_CONVERSATION_UUID,
    generate_topic_summary: bool = False,
    media_type: str = MEDIA_TYPE_JSON,
    endpoint_path: str = ENDPOINT_PATH_QUERY,
    root_span: Any = None,
) -> PreparedQueryRun:
    """Build prepared query run state with stable defaults for handler tests."""
    settings = AgentSettings(
        provider="openai",
        model="gpt-test",
        knowledge=KnowledgeSettings(
            sources=[
                KnowledgeSourceSettings(id="alpha", enabled=True),
                KnowledgeSourceSettings(id="beta", enabled=False),
            ]
        ),
    )
    return PreparedQueryRun(
        original_request=query_request(
            query,
            conversation_id=conversation_id,
            generate_topic_summary=generate_topic_summary,
            media_type=media_type,
        ),
        settings=settings,
        resolved=ResolvedAgentRun(
            run_id="run_test",
            conversation_id=conversation_id,
            message_history=[],
        ),
        prompt=query,
        auth=MOCK_AUTH,
        generate_topic_summary=generate_topic_summary,
        started_at=datetime(2024, 1, 1, tzinfo=UTC),
        endpoint_path=endpoint_path,
        request_id="req_test",
        media_type=media_type,
        root_span=root_span if root_span is not None else trace.INVALID_SPAN,
        available_quotas={},
    )
