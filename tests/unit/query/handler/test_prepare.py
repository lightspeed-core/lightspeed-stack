"""Tests for query handler prepare helpers and prepare_run."""

import base64
from types import SimpleNamespace

import pytest
from pydantic_ai.messages import ImageUrl, TextContent
from pytest_mock import MockerFixture

from agent.types.settings import AgentSettings
from agent.types.settings.knowledge import KnowledgeSettings, KnowledgeSourceSettings
from constants import ENDPOINT_PATH_STREAMING_QUERY, MEDIA_TYPE_JSON
from conversations.agent_history.models import ResolvedAgentRun
from models.api.requests import QueryRequest
from models.common.query import Attachment
from models.config import Action
from query.handler.prepare import (
    _prompt,
    _settings,
    prepare_run,
    want_topic_summary,
)
from query.handler.types import PreparedQueryRun
from tests.unit.query.handler.helpers import (
    MOCK_AUTH,
    TEST_CONVERSATION_UUID,
    http_request,
    query_request,
)
from utils.mcp.mcp_headers import McpHeaders
from utils.otel_tracing import SpanAttributes, SpanEvents


class TestWantTopicSummary:
    """want_topic_summary only titles a new stored conversation."""

    def test_enabled_for_new_thread(self) -> None:
        """Flag set and no conversation id requests a topic summary."""
        request = query_request(generate_topic_summary=True)
        assert want_topic_summary(request)

    @pytest.mark.parametrize(
        "request_body",
        [
            query_request(generate_topic_summary=False),
            query_request(
                generate_topic_summary=True,
                conversation_id=TEST_CONVERSATION_UUID,
            ),
        ],
    )
    def test_disabled_when_opted_out_or_continuing(
        self, request_body: QueryRequest
    ) -> None:
        """Continued threads or an explicit false skip topic summary."""
        assert not want_topic_summary(request_body)


class TestPrompt:
    """_prompt builds text or multimodal agent input."""

    def test_plain_query_text(self) -> None:
        """A query without images becomes a string prompt."""
        assert _prompt(query_request("hello")) == "hello"

    def test_image_attachments_use_multimodal_builder(
        self, mocker: MockerFixture
    ) -> None:
        """Image attachments route through build_multimodal_input."""
        multimodal = [
            TextContent(content="hello"),
            ImageUrl(url="data:image/png;base64,AA"),
        ]
        build = mocker.patch(
            "query.handler.prepare.build_multimodal_input",
            return_value=multimodal,
        )
        image_data = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 10).decode()
        request = query_request(
            "see this",
            attachments=[
                Attachment(
                    attachment_type="image",
                    content_type="image/jpeg",
                    content=image_data,
                )
            ],
        )
        assert _prompt(request) is multimodal
        build.assert_called_once()
        assert build.call_args.args[0] == "see this"


class TestSettings:  # pylint: disable=too-few-public-methods
    """_settings honors no_tools for knowledge sources."""

    def test_no_tools_disables_knowledge_sources(self, mocker: MockerFixture) -> None:
        """Knowledge sources are turned off when the client disables tools."""
        settings = AgentSettings(
            provider="openai",
            model="gpt-test",
            knowledge=KnowledgeSettings(
                sources=[
                    KnowledgeSourceSettings(id="alpha", enabled=True),
                    KnowledgeSourceSettings(id="beta", enabled=True),
                ]
            ),
        )
        mocker.patch(
            "query.handler.prepare.AgentSettings.from_query_request",
            return_value=settings,
        )
        request = http_request()
        query_request_body = query_request(no_tools=True)

        result = _settings(request, query_request_body, "token")

        assert all(not source.enabled for source in result.knowledge.sources)


@pytest.mark.asyncio
async def test_prepare_run_assembles_state(mocker: MockerFixture) -> None:
    """prepare_run runs validation and returns prepared query run state."""
    mocker.patch("query.handler.prepare.check_configuration_loaded")
    mocker.patch("query.handler.prepare.check_mcp_auth", new=mocker.AsyncMock())
    mocker.patch("query.handler.prepare.check_tokens_available")
    mocker.patch("query.handler.prepare.validate_model_provider_override")
    mocker.patch("query.handler.prepare.validate_shield_ids_override")
    mocker.patch("query.handler.prepare.get_shields_for_request", return_value=[])
    validate_attachments = mocker.patch(
        "query.handler.prepare.validate_attachments_metadata"
    )
    mocker.patch(
        "query.handler.prepare.AgentHistoryService",
        return_value=SimpleNamespace(store=object()),
    )
    resolved = ResolvedAgentRun(
        run_id="run_1",
        conversation_id=TEST_CONVERSATION_UUID,
        message_history=[],
    )
    mocker.patch(
        "query.handler.prepare.resolve_run_context",
        new=mocker.AsyncMock(return_value=resolved),
    )
    settings = AgentSettings(
        provider="openai",
        model="gpt-test",
        knowledge=KnowledgeSettings(sources=[]),
    )
    mocker.patch(
        "query.handler.prepare.AgentSettings.from_query_request",
        return_value=settings,
    )
    set_span_attributes = mocker.patch("query.handler.prepare.set_span_attributes")
    add_span_event = mocker.patch("query.handler.prepare.add_span_event")
    mocker.patch("query.handler.prepare.anonymize_value", return_value="anon")
    mocker.patch("query.handler.prepare.get_suid", return_value="req_prepare")

    http = http_request()
    http.state.authorized_actions = {Action.READ_OTHERS_CONVERSATIONS}
    prepared_request = query_request(
        "hello",
        generate_topic_summary=True,
        attachments=[
            Attachment(
                attachment_type="log",
                content_type="text/plain",
                content="notes",
            )
        ],
    )
    span = mocker.Mock()
    mcp_headers: McpHeaders = {}

    prepared = await prepare_run(
        http,
        prepared_request,
        MOCK_AUTH,
        mcp_headers,
        span,
        endpoint_path=ENDPOINT_PATH_STREAMING_QUERY,
    )

    assert isinstance(prepared, PreparedQueryRun)
    assert prepared.settings is settings
    assert prepared.resolved is resolved
    assert "hello" in prepared.prompt
    assert "notes" in prepared.prompt
    assert prepared.generate_topic_summary is True
    assert prepared.endpoint_path == ENDPOINT_PATH_STREAMING_QUERY
    assert prepared.request_id == "req_prepare"
    assert prepared.media_type == MEDIA_TYPE_JSON
    validate_attachments.assert_called_once()
    add_span_event.assert_called_with(span, SpanEvents.VALIDATION_COMPLETED)
    span_attributes = set_span_attributes.call_args.args[1]
    assert span_attributes[SpanAttributes.INPUT] == "hello"
    assert span_attributes[SpanAttributes.REQUEST_ATTACHMENTS_COUNT] == 1
    assert span_attributes[SpanAttributes.USER_ID] == "anon"
