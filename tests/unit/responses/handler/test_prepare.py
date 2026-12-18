"""Tests for Responses handler prepare helpers and prepare_run."""

from types import SimpleNamespace

import pytest
from pydantic_ai.messages import ImageUrl, TextContent
from pytest_mock import MockerFixture

from conversations.agent_history.models import ResolvedAgentRun
from models.api.requests.responses import ResponsesRequest
from responses.handler.prepare import (
    attachment_count,
    input_text,
    merge_header_enabled,
    prepare_run,
    user_agent,
    want_topic_summary,
)
from responses.handler.types import PreparedResponsesRun
from responses.models import ResponsePrompt
from responses.models.content import InputFilePart, InputImagePart, InputTextPart
from responses.models.items import ResponseMessage
from responses.prompt import run_input_from_response_input
from tests.unit.responses.handler.helpers import MOCK_AUTH, http_request
from utils.otel_tracing import SpanAttributes


class TestUserAgent:
    """user_agent sanitizes the incoming header."""

    def test_missing_header(self) -> None:
        """None when the header is absent."""
        assert user_agent(http_request()) is None

    def test_strips_control_characters(self) -> None:
        """Control characters are dropped before telemetry."""
        request = http_request({"User-Agent": "ok\nagent\r\x01"})
        assert user_agent(request) == "okagent"

    def test_truncates_long_value(self) -> None:
        """Values longer than 128 characters are truncated."""
        request = http_request({"User-Agent": "a" * 200})
        assert user_agent(request) == "a" * 128

    def test_all_control_characters_become_none(self) -> None:
        """A header that sanitizes to empty is treated as missing."""
        request = http_request({"User-Agent": "\n\r"})
        assert user_agent(request) is None


class TestInputText:
    """input_text reads the current agent prompt, not replayed history."""

    def test_string_prompt(self) -> None:
        """A string prompt is returned unchanged."""
        assert input_text("hello") == "hello"

    def test_missing_prompt(self) -> None:
        """No current user turn yields an empty string."""
        assert input_text(None) == ""

    def test_joins_text_parts(self) -> None:
        """Multimodal prompts contribute text parts only."""
        prompt = [
            TextContent(content="see"),
            ImageUrl(url="https://example.com/a.png"),
            TextContent(content="this"),
        ]
        assert input_text(prompt) == "see\n\nthis"

    def test_stateless_history_is_not_in_prompt_text(self) -> None:
        """Partitioned input uses the last user message as the prompt."""
        run_input = run_input_from_response_input(
            [
                ResponseMessage(role="user", content="old"),
                ResponseMessage(role="assistant", content="prior answer"),
                ResponseMessage(role="user", content="new question"),
            ]
        )
        assert input_text(run_input.prompt) == "new question"
        assert run_input.message_history


class TestAttachmentCount:
    """attachment_count counts non-text parts on the current prompt."""

    def test_string_prompt_is_zero(self) -> None:
        """Plain text has no attachments."""
        assert attachment_count("hello") == 0
        assert attachment_count(None) == 0

    def test_historical_attachments_are_not_counted(self) -> None:
        """Only attachments on the partitioned current prompt count."""
        run_input = run_input_from_response_input(
            [
                ResponseMessage(
                    role="user",
                    content=[
                        InputTextPart(text="old"),
                        InputFilePart(
                            filename="notes.txt",
                            file_url="https://example.com/notes.txt",
                        ),
                    ],
                ),
                ResponseMessage(role="assistant", content="ok"),
                ResponseMessage(
                    role="user",
                    content=[
                        InputTextPart(text="see"),
                        InputImagePart(image_url="https://example.com/a.png"),
                    ],
                ),
            ]
        )
        assert attachment_count(run_input.prompt) == 1
        assert input_text(run_input.prompt) == "see"


class TestMergeHeaderEnabled:
    """merge_header_enabled reads X-LCS-Merge-Server-Tools."""

    def test_true_is_case_insensitive(self) -> None:
        """true in any case enables merge."""
        assert merge_header_enabled(http_request({"X-LCS-Merge-Server-Tools": "TRUE"}))

    def test_missing_or_other_value_is_false(self) -> None:
        """Absent or non-true values leave merge off."""
        assert not merge_header_enabled(http_request())
        assert not merge_header_enabled(
            http_request({"X-LCS-Merge-Server-Tools": "yes"})
        )


class TestWantTopicSummary:
    """want_topic_summary only titles a new stored conversation."""

    def test_new_stored_conversation(self) -> None:
        """Store plus the flag and no continuation ids is true."""
        request = ResponsesRequest(input="hi", store=True, generate_topic_summary=True)
        assert want_topic_summary(request)

    def test_null_flag_defaults_to_true(self) -> None:
        """A JSON null generate_topic_summary is treated as true, matching the old endpoint."""
        request = ResponsesRequest(input="hi", store=True, generate_topic_summary=None)
        assert want_topic_summary(request)

    @pytest.mark.parametrize(
        "responses_request",
        [
            ResponsesRequest(input="hi", store=False, generate_topic_summary=True),
            ResponsesRequest(input="hi", store=True, generate_topic_summary=False),
            ResponsesRequest(
                input="hi",
                store=True,
                generate_topic_summary=True,
                conversation="550e8400-e29b-41d4-a716-446655440000",
            ),
            ResponsesRequest(
                input="hi",
                store=True,
                generate_topic_summary=True,
                previous_response_id="resp_abc",
            ),
        ],
    )
    def test_disabled_when_not_a_new_stored_thread(
        self, responses_request: ResponsesRequest
    ) -> None:
        """Stateless, opted-out, or continued threads skip the summary."""
        assert not want_topic_summary(responses_request)


@pytest.mark.asyncio
async def test_prepare_run_assembles_state(mocker: MockerFixture) -> None:
    """prepare_run wires validation, history, and settings into PreparedResponsesRun."""
    mocker.patch("responses.handler.prepare.check_configuration_loaded")
    mocker.patch("responses.handler.prepare.check_mcp_auth", new=mocker.AsyncMock())
    mocker.patch("responses.handler.prepare.check_tokens_available")
    mocker.patch("responses.handler.prepare.validate_model_provider_override")
    mocker.patch(
        "responses.handler.prepare.AgentHistoryService",
        return_value=SimpleNamespace(store=object()),
    )
    resolved = ResolvedAgentRun(
        run_id="resp_1", conversation_id="conv_abc", message_history=[]
    )
    mocker.patch(
        "responses.handler.prepare.resolve_run_context",
        new=mocker.AsyncMock(return_value=resolved),
    )
    settings = SimpleNamespace(instructions="applied")
    mocker.patch(
        "responses.handler.prepare.AgentSettings.from_responses_request",
        return_value=settings,
    )
    mocker.patch(
        "responses.handler.prepare.get_rh_identity_context",
        return_value=("org", "user"),
    )
    prompt = ResponsePrompt(
        id="pmpt_5c76d7f7c633ef97477adeb2f642150d8d08e8a6526e9909",
        variables={"name": "Alice"},
    )
    render = mocker.patch(
        "responses.handler.prepare.render_prompt", return_value="rendered"
    )
    set_span_attributes = mocker.patch("responses.handler.prepare.set_span_attributes")
    mocker.patch("responses.handler.prepare.add_span_event")
    mocker.patch("responses.handler.prepare.anonymize_value", return_value="anon")
    register_stream = mocker.patch("responses.handler.prepare.register_stream")

    request = http_request({"User-Agent": "pytest", "X-LCS-Merge-Server-Tools": "true"})
    responses_request = ResponsesRequest(
        input="hello",
        store=True,
        generate_topic_summary=True,
        safety_identifier="safe-1",
        prompt=prompt,
    )
    background = mocker.Mock()
    span = mocker.Mock()

    prepared = await prepare_run(
        request,
        responses_request,
        MOCK_AUTH,
        {},
        background,
        span,
    )

    assert isinstance(prepared, PreparedResponsesRun)
    assert prepared.settings is settings
    assert prepared.resolved is resolved
    assert prepared.filter_server_tools is True
    assert prepared.generate_topic_summary is True
    assert prepared.user_agent == "pytest"
    assert prepared.input_text == "hello"
    assert prepared.rendered_prompt == "rendered"
    assert prepared.run_input.prompt == "hello"
    # stream: false: no interrupt registration, no token (LCORE-4767)
    assert prepared.cancellation_token is None
    register_stream.assert_not_called()
    render.assert_called_once_with(prompt)
    span_attributes = set_span_attributes.call_args.args[1]
    assert span_attributes[SpanAttributes.INPUT] == "hello"
    assert span_attributes[SpanAttributes.REQUEST_ATTACHMENTS_COUNT] == 0
    assert span_attributes[SpanAttributes.SAFETY_IDENTIFIER] == "safe-1"
    assert span_attributes[SpanAttributes.USER_ID] == "anon"


@pytest.mark.asyncio
async def test_prepare_run_registers_a_streaming_run_for_interrupts(
    mocker: MockerFixture,
) -> None:
    """A streaming request is registered under its response id with a token (LCORE-4767).

    The registry key is the run id, which ``response.created`` carries as
    ``response.id``; the client passes it to the interrupt endpoint.
    """
    mocker.patch("responses.handler.prepare.check_configuration_loaded")
    mocker.patch("responses.handler.prepare.check_mcp_auth", new=mocker.AsyncMock())
    mocker.patch("responses.handler.prepare.check_tokens_available")
    mocker.patch("responses.handler.prepare.validate_model_provider_override")
    mocker.patch(
        "responses.handler.prepare.AgentHistoryService",
        return_value=SimpleNamespace(store=object()),
    )
    resolved = ResolvedAgentRun(
        run_id="resp_stream_1", conversation_id="conv_abc", message_history=[]
    )
    mocker.patch(
        "responses.handler.prepare.resolve_run_context",
        new=mocker.AsyncMock(return_value=resolved),
    )
    mocker.patch(
        "responses.handler.prepare.AgentSettings.from_responses_request",
        return_value=SimpleNamespace(instructions=None),
    )
    mocker.patch(
        "responses.handler.prepare.get_rh_identity_context", return_value=("o", "u")
    )
    mocker.patch("responses.handler.prepare.set_span_attributes")
    mocker.patch("responses.handler.prepare.add_span_event")
    register_stream = mocker.patch("responses.handler.prepare.register_stream")

    prepared = await prepare_run(
        http_request({}),
        ResponsesRequest(input="hello", store=True, stream=True),
        MOCK_AUTH,
        {},
        mocker.Mock(),
        mocker.Mock(),
    )

    assert prepared.cancellation_token is not None
    register_stream.assert_called_once_with(
        "resp_stream_1", MOCK_AUTH[0], prepared.cancellation_token, "conv_abc"
    )
