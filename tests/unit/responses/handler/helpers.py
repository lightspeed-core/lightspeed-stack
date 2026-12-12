"""Shared builders for Responses handler tests."""

from datetime import UTC, datetime
from typing import Any, Optional

from fastapi import BackgroundTasks
from opentelemetry import trace
from pytest_mock import MockerFixture
from starlette.requests import Request

from agent.execution.prepared import AgentRun
from agent.types.settings.agent import AgentSettings
from agent.types.settings.knowledge import KnowledgeSettings, KnowledgeSourceSettings
from authentication.interface import AuthTuple
from conversations.agent_history.models import ResolvedAgentRun
from models.api.requests.responses import ResponsesRequest
from responses.handler.types import PreparedResponsesRun
from responses.models import InputTool
from responses.models.response import ResponseObject
from responses.prompt.types import ResponsesAgentRunInput
from tests.unit.agent.execution.helpers import make_run
from utils.suid import normalize_conversation_id

MOCK_AUTH: AuthTuple = ("mock_user_id", "mock_username", False, "mock_token")
TEST_CONVERSATION_UUID = "c5260aec-4d82-4370-9fdf-05cf908b3f16"
TEST_CONVERSATION_ID = f"conv_{TEST_CONVERSATION_UUID}"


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
    store: bool = True,
    stream: bool = False,
    conversation_id: Optional[str] = TEST_CONVERSATION_ID,
    generate_topic_summary: bool = False,
    filter_server_tools: bool = False,
    instructions: Optional[str] = "be helpful",
    tools: Optional[list[InputTool]] = None,
    include: Optional[list[Any]] = None,
    input_text: str = "hello",
    user_agent: Optional[str] = "pytest",
    root_span: Any = None,
) -> PreparedResponsesRun:
    """Build prepared run state with stable defaults for handler tests."""
    request = ResponsesRequest(
        input=input_text,
        store=store,
        stream=stream,
        tools=tools,
        include=include,
        instructions=instructions,
        conversation=(
            normalize_conversation_id(conversation_id)
            if conversation_id is not None
            else None
        ),
    )
    settings = AgentSettings(
        provider="openai",
        model="gpt-test",
        instructions=instructions,
        knowledge=KnowledgeSettings(
            sources=[
                KnowledgeSourceSettings(id="alpha", enabled=True),
                KnowledgeSourceSettings(id="beta", enabled=False),
            ]
        ),
    )
    return PreparedResponsesRun(
        original_request=request,
        settings=settings,
        resolved=ResolvedAgentRun(
            run_id="resp_test",
            conversation_id=conversation_id,
            message_history=[],
        ),
        run_input=ResponsesAgentRunInput(prompt=input_text),
        auth=MOCK_AUTH,
        filter_server_tools=filter_server_tools,
        generate_topic_summary=generate_topic_summary,
        started_at=datetime(2024, 1, 1, tzinfo=UTC),
        endpoint_path="/v1/responses",
        background_tasks=BackgroundTasks(),
        rh_identity_context=("org", "user"),
        user_agent=user_agent,
        input_text=input_text,
        root_span=root_span if root_span is not None else trace.INVALID_SPAN,
        rendered_prompt=None,
        available_quotas={},
    )


def make_response(
    *,
    response_id: str = "resp_test",
    output_text: str = "done",
    status: str = "completed",
) -> ResponseObject:
    """Minimal OpenResponses envelope for handler tests."""
    return ResponseObject(
        id=response_id,
        model="openai/gpt-test",
        created_at=1700000000,
        status=status,
        output=[],
        available_quotas={},
        output_text=output_text,
    )


def make_projected_run(
    mocker: MockerFixture,
    prepared: PreparedResponsesRun,
    *,
    output_text: str = "done",
    status: str = "completed",
) -> AgentRun[Any]:
    """Build an in-flight run whose projector already has a final envelope."""
    projector = mocker.MagicMock()
    projector.final_response = make_response(output_text=output_text, status=status)
    return make_run(mocker, prepared, projector=projector)
