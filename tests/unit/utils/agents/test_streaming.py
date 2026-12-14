"""Unit tests for utils.agents.streaming module."""

# pylint: disable=too-many-lines

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Callable
from typing import Any, Optional

import pytest
from fastapi import HTTPException
from ogx_api.openai_responses import OpenAIResponseMessage
from ogx_client import ApiException
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags
from pydantic_ai import AgentRunResultEvent, CancellationToken, RunCancelled
from pydantic_ai.exceptions import AgentRunError
from pydantic_ai.messages import (
    FinishReason,
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ImageUrl,
    ModelResponse,
    NativeToolCallPart,
    NativeToolReturnPart,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.native_tools import WebSearchTool
from pydantic_ai.usage import RunUsage
from pytest_mock import MockerFixture

from constants import (
    ENDPOINT_PATH_STREAMING_QUERY,
    INTERRUPTED_RESPONSE_MESSAGE,
    MEDIA_TYPE_JSON,
    MEDIA_TYPE_TEXT,
)
from models.api.requests import QueryRequest
from models.api.responses.error import PromptTooLongResponse
from models.common.agents import (
    AgentRunDeps,
    AgentTurnAccumulator,
    AgentTurnArtifacts,
    CompactionStreamPayload,
    TokenStreamPayload,
    ToolCallStreamPayload,
    ToolResultStreamPayload,
    TurnCompleteStreamPayload,
)
from models.common.query import Attachment as QueryAttachment
from models.common.responses.contexts import ResponseGeneratorContext
from models.common.responses.responses_api_params import ResponsesApiParams
from models.common.turn_summary import RAGChunk, RAGContext, TurnSummary
from utils.agents.query import AgentFinishReason
from utils.agents.streaming import (
    DEFAULT_REFUSAL_RESPONSE,
    agent_response_generator,
    dispatch_stream_event,
    generate_agent_response,
    retrieve_agent_response_generator,
    serialize_event,
)
from utils.otel_tracing import SpanAttributes, SpanEvents
from utils.pending_turn import PendingTurn
from utils.stream_interrupts import build_interrupted_response
from utils.streaming_sse import stream_compaction_event
from utils.tiered_compaction import CompactionStartedEvent
from utils.token_counter import TokenCounter

INTERRUPTED_INDICATOR = f"\n\n*{INTERRUPTED_RESPONSE_MESSAGE}*"

TEST_CONVERSATION_ID = "123e4567-e89b-12d3-a456-426614174000"


def _dummy_root_span() -> Any:
    """Non-recording root span for generate_agent_response call sites."""
    return NonRecordingSpan(
        SpanContext(
            trace_id=0x1,
            span_id=0x2,
            is_remote=False,
            trace_flags=TraceFlags(0x01),
        )
    )


@pytest.fixture(name="turn_state")
def turn_state_fixture() -> AgentTurnAccumulator:
    """Create a fresh agent turn accumulator for dispatch tests."""
    return AgentTurnAccumulator(
        vector_store_ids=["vs-001"],
        rag_id_mapping={"vs-001": "ocp-docs"},
        turn_summary=TurnSummary(),
    )


@pytest.fixture(name="make_responses_params")
def make_responses_params_fixture() -> Callable[..., ResponsesApiParams]:
    """Return a factory that builds ResponsesApiParams for streaming tests."""

    def _make(
        *,
        model: str = "provider1/model1",
        input_text: str = "What is OpenShift?",
        conversation: Optional[str] = TEST_CONVERSATION_ID,
        omit_conversation: bool = False,
    ) -> ResponsesApiParams:
        return ResponsesApiParams.model_validate(
            {
                "model": model,
                "input": input_text,
                "conversation": conversation,
                "stream": True,
                "store": True,
                "omit_conversation": omit_conversation,
            }
        )

    return _make


@pytest.fixture(name="responses_params")
def responses_params_fixture(
    make_responses_params: Callable[..., ResponsesApiParams],
) -> ResponsesApiParams:
    """Default ResponsesApiParams for agent streaming tests."""
    return make_responses_params()


@pytest.fixture(name="make_generator_context")
def make_generator_context_fixture(
    mocker: MockerFixture,
) -> Callable[..., ResponseGeneratorContext]:
    """Return a factory that builds ResponseGeneratorContext mocks."""

    def _make(
        *,
        conversation_id: str = TEST_CONVERSATION_ID,
        request_id: str = "223e4567-e89b-12d3-a456-426614174000",
        user_id: str = "user_123",
        query: str = "What is OpenShift?",
        media_type: Optional[str] = MEDIA_TYPE_JSON,
        generate_topic_summary: bool = False,
        conversation_id_in_request: Optional[str] = TEST_CONVERSATION_ID,
    ) -> ResponseGeneratorContext:
        context = mocker.Mock(spec=ResponseGeneratorContext)
        context.conversation_id = conversation_id
        context.request_id = request_id
        context.user_id = user_id
        context.skip_userid_check = False
        context.model_id = "provider1/model1"
        context.started_at = "2024-01-01T00:00:00Z"
        context.client = mocker.AsyncMock()
        context.inline_rag_context = RAGContext()
        context.vector_store_ids = []
        context.rag_id_mapping = {}
        context.cancellation_token = CancellationToken()
        context.query_request = QueryRequest(
            query=query,
            media_type=media_type,
            conversation_id=conversation_id_in_request,
            generate_topic_summary=generate_topic_summary,
        )  # pyright: ignore[reportCallIssue]
        return context

    return _make


@pytest.fixture(name="make_agent_run_result")
def make_agent_run_result_fixture(mocker: MockerFixture) -> Callable[..., Any]:
    """Return a factory that builds mock AgentRunResult objects."""

    def _make(
        *,
        content: str = "Hello from the agent.",
        response_id: str = "response-123",
        input_tokens: int = 10,
        output_tokens: int = 5,
        finish_reason: Optional[FinishReason] = "stop",
        provider_details: Optional[dict[str, Any]] = None,
    ) -> Any:
        model_response = ModelResponse(
            parts=[TextPart(content=content)],
            finish_reason=finish_reason,
            provider_response_id=response_id,
            provider_details=provider_details,
        )
        run_result = mocker.MagicMock()
        run_result.response = model_response
        run_result.usage = RunUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            requests=1,
        )
        return run_result

    return _make


@pytest.fixture(name="patch_recording_metrics")
def patch_recording_metrics_fixture(mocker: MockerFixture) -> None:
    """Patch LLM recording helpers so agent streaming tests stay isolated."""
    mocker.patch("utils.agents.query.recording.record_llm_token_usage")
    mocker.patch("utils.agents.query.recording.record_llm_call")


@pytest.fixture(name="patch_streaming_configuration")
def patch_streaming_configuration_fixture(mocker: MockerFixture) -> None:
    """Patch streaming module configuration for isolated agent streaming tests."""
    mock_config = mocker.MagicMock()
    mock_config.skills = None
    mocker.patch("utils.agents.streaming.configuration", mock_config)


@pytest.fixture(autouse=True, name="stream_interrupt_mocks")
def stream_interrupt_mocks_fixture(mocker: MockerFixture) -> dict[str, Any]:
    """Patch deregister_stream for wrapper tests."""
    deregister = mocker.patch("utils.agents.streaming.deregister_stream")
    return {"deregister": deregister}


class TestSerializeEvent:
    """Tests for serialize_event."""

    def test_serializes_json_payload(self) -> None:
        """Test JSON media type uses payload.serialize_json."""
        payload = TokenStreamPayload.create(chunk_id=0, token="Hello")

        result = serialize_event(payload, MEDIA_TYPE_JSON)

        assert result.startswith("data: ")
        parsed = json.loads(result.replace("data: ", "").strip())
        assert parsed["event"] == "token"
        assert parsed["data"]["token"] == "Hello"

    def test_serializes_text_payload(self) -> None:
        """Test text media type uses payload.serialize_text."""
        payload = TokenStreamPayload.create(chunk_id=0, token="Hello")

        result = serialize_event(payload, MEDIA_TYPE_TEXT)

        assert result == "Hello"


class TestDispatchStreamEvent:
    """Tests for dispatch_stream_event singledispatch handlers."""

    def test_unknown_event_returns_none(self, turn_state: AgentTurnAccumulator) -> None:
        """Test unregistered event kinds are ignored."""
        unknown = type("UnknownEvent", (), {"event_kind": "unknown"})()

        assert dispatch_stream_event(unknown, turn_state) is None  # type: ignore[arg-type]

    def test_compaction_started_emits_the_public_compaction_event(self) -> None:
        """The run-stream start event maps to today's SSE compaction payload (LCORE-4693)."""
        state = AgentTurnAccumulator(
            vector_store_ids=[],
            rag_id_mapping={},
            turn_summary=TurnSummary(),
            conversation_id=TEST_CONVERSATION_ID,
        )
        event = CompactionStartedEvent(message_count=7, target_tokens=500)

        payload = dispatch_stream_event(event, state)

        assert isinstance(payload, CompactionStreamPayload)
        assert payload.serialize_json() == stream_compaction_event(TEST_CONVERSATION_ID)
        assert payload.serialize_text() == ""
        assert state.chunk_id == 0

    def test_part_start_text_emits_token(
        self, turn_state: AgentTurnAccumulator
    ) -> None:
        """Test text part start emits a token payload and increments chunk id."""
        event = PartStartEvent(index=0, part=TextPart(content="Hi"))

        payload = dispatch_stream_event(event, turn_state)

        assert isinstance(payload, TokenStreamPayload)
        assert payload.data.token == "Hi"
        assert payload.data.id == 0
        assert turn_state.chunk_id == 1
        assert turn_state.text_parts == ["Hi"]

    def test_part_start_empty_text_emits_empty_token(
        self, turn_state: AgentTurnAccumulator
    ) -> None:
        """Test empty text at part start still produces a token payload."""
        event = PartStartEvent(index=0, part=TextPart(content=""))

        payload = dispatch_stream_event(event, turn_state)

        assert isinstance(payload, TokenStreamPayload)
        assert payload.data.token == ""

    def test_part_delta_empty_text_emits_empty_token(
        self, turn_state: AgentTurnAccumulator
    ) -> None:
        """Test empty text delta still produces a token payload."""
        event = PartDeltaEvent(index=0, delta=TextPartDelta(content_delta=""))

        payload = dispatch_stream_event(event, turn_state)

        assert isinstance(payload, TokenStreamPayload)
        assert payload.data.token == ""

    def test_part_end_empty_text_falls_back_to_buffered_parts(
        self, turn_state: AgentTurnAccumulator
    ) -> None:
        """Test empty text part end appends buffered deltas when content is empty."""
        turn_state.text_parts = ["buffered"]
        event = PartEndEvent(index=0, part=TextPart(content=""))

        payload = dispatch_stream_event(event, turn_state)

        assert payload is None
        assert turn_state.turn_summary.llm_response == "buffered\n\n"
        assert turn_state.text_parts == []

    def test_part_delta_text_emits_token(
        self, turn_state: AgentTurnAccumulator
    ) -> None:
        """Test text delta emits incremental token payload."""
        event = PartDeltaEvent(index=0, delta=TextPartDelta(content_delta=" there"))

        payload = dispatch_stream_event(event, turn_state)

        assert isinstance(payload, TokenStreamPayload)
        assert payload.data.token == " there"

    def test_part_end_text_updates_turn_summary(
        self, turn_state: AgentTurnAccumulator
    ) -> None:
        """Test text part end appends buffered text to turn summary."""
        turn_state.text_parts = ["Hello", " world"]
        event = PartEndEvent(index=0, part=TextPart(content="Hello world"))

        payload = dispatch_stream_event(event, turn_state)

        assert payload is None
        assert turn_state.turn_summary.llm_response == "Hello world"
        assert turn_state.text_parts == []

    def test_agent_run_result_sets_summary_and_emits_turn_complete(
        self,
        turn_state: AgentTurnAccumulator,
        make_agent_run_result: Callable[..., Any],
    ) -> None:
        """Test final run result stores id and emits turn_complete payload."""
        run_result = make_agent_run_result(
            content="Final answer",
            response_id="resp-final-1",
        )
        event = AgentRunResultEvent(result=run_result)

        payload = dispatch_stream_event(event, turn_state)

        assert isinstance(payload, TurnCompleteStreamPayload)
        assert payload.data.token == "Final answer"
        assert turn_state.run_result is run_result
        assert turn_state.turn_summary.id == "resp-final-1"

    def test_agent_run_result_content_filter_uses_refusal_text(
        self,
        turn_state: AgentTurnAccumulator,
        make_agent_run_result: Callable[..., Any],
    ) -> None:
        """Test content_filter finish reason prefers provider refusal text."""
        run_result = make_agent_run_result(
            content="",
            finish_reason="content_filter",
            provider_details={"refusal_response": "Policy blocked this."},
        )
        event = AgentRunResultEvent(result=run_result)

        payload = dispatch_stream_event(event, turn_state)

        assert isinstance(payload, TurnCompleteStreamPayload)
        assert payload.data.token == "Policy blocked this."

    def test_agent_run_result_content_filter_default_refusal(
        self,
        turn_state: AgentTurnAccumulator,
        make_agent_run_result: Callable[..., Any],
    ) -> None:
        """Test content_filter without refusal details uses default message."""
        run_result = make_agent_run_result(
            content="",
            finish_reason="content_filter",
            provider_details={},
        )
        event = AgentRunResultEvent(result=run_result)

        payload = dispatch_stream_event(event, turn_state)

        assert isinstance(payload, TurnCompleteStreamPayload)
        assert payload.data.token == DEFAULT_REFUSAL_RESPONSE

    def test_function_tool_call_emits_tool_call_payload(
        self, turn_state: AgentTurnAccumulator
    ) -> None:
        """Test function tool call events emit tool_call SSE payloads."""
        part = ToolCallPart(tool_name="fn", args={"x": 1}, tool_call_id="call-1")
        event = FunctionToolCallEvent(part=part)

        payload = dispatch_stream_event(event, turn_state)

        assert payload is not None
        assert payload.event == "tool_call"
        assert payload.data.name == "fn"

    def test_function_tool_result_emits_tool_result_payload(
        self, turn_state: AgentTurnAccumulator
    ) -> None:
        """Test function tool result events emit tool_result SSE payloads."""
        part = ToolReturnPart(
            tool_name="fn",
            content={"result": 1},
            tool_call_id="call-1",
        )
        event = FunctionToolResultEvent(part=part)

        payload = dispatch_stream_event(event, turn_state)

        assert payload is not None
        assert payload.event == "tool_result"

    def test_part_start_native_tool_return_emits_tool_result(
        self, turn_state: AgentTurnAccumulator
    ) -> None:
        """Test native tool return at part start emits tool_result SSE payload."""
        part = NativeToolReturnPart(
            tool_name=WebSearchTool.kind,
            tool_call_id="ws-return-1",
            content={"status": "success", "query": "OpenShift"},
        )
        event = PartStartEvent(index=0, part=part)

        payload = dispatch_stream_event(event, turn_state)

        assert isinstance(payload, ToolResultStreamPayload)
        assert payload.event == "tool_result"
        assert payload.data.id == "ws-return-1"
        assert turn_state.turn_summary.tool_results == [payload.data]

    def test_part_start_native_tool_return_returns_none_when_skipped(
        self,
        turn_state: AgentTurnAccumulator,
        mocker: MockerFixture,
    ) -> None:
        """Test unknown native tool returns at part start are ignored."""
        mocker.patch("utils.agents.tool_processor.logger.warning")
        part = NativeToolReturnPart(
            tool_name="unknown",
            tool_call_id="unk-return",
            content={"status": "success"},
        )
        event = PartStartEvent(index=0, part=part)

        payload = dispatch_stream_event(event, turn_state)

        assert payload is None
        assert not turn_state.turn_summary.tool_results

    def test_part_end_native_tool_call_emits_tool_call(
        self, turn_state: AgentTurnAccumulator
    ) -> None:
        """Test native tool call at part end emits tool_call SSE payload."""
        part = NativeToolCallPart(
            tool_name=WebSearchTool.kind,
            args={"query": "OpenShift"},
            tool_call_id="ws-call-1",
        )
        event = PartEndEvent(index=0, part=part)

        payload = dispatch_stream_event(event, turn_state)

        assert isinstance(payload, ToolCallStreamPayload)
        assert payload.event == "tool_call"
        assert payload.data.id == "ws-call-1"
        assert turn_state.turn_summary.tool_calls == [payload.data]

    def test_part_end_native_tool_call_returns_none_when_skipped(
        self,
        turn_state: AgentTurnAccumulator,
        mocker: MockerFixture,
    ) -> None:
        """Test unknown native tool calls at part end are ignored."""
        mocker.patch("utils.agents.tool_processor.logger.warning")
        part = NativeToolCallPart(
            tool_name="unknown",
            args={},
            tool_call_id="unk-call",
        )
        event = PartEndEvent(index=0, part=part)

        payload = dispatch_stream_event(event, turn_state)

        assert payload is None
        assert not turn_state.turn_summary.tool_calls


def capture_conversation_writes(context: Any) -> list[Any]:
    """Wire a stateful fake onto the client and return the captured items."""
    stored: list[Any] = []

    async def _create(
        _conversation_id: str, *, add_items_request: Any = None, **_kwargs: Any
    ) -> None:
        stored.extend(getattr(add_items_request, "items", add_items_request) or [])

    context.client.items.create = _create
    return stored


@pytest.mark.usefixtures("patch_streaming_configuration")
class TestRetrieveAgentResponseGenerator:
    """Tests for retrieve_agent_response_generator."""

    @pytest.mark.asyncio
    async def test_success_returns_agent_generator(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
    ) -> None:
        """Test successful path builds agent and returns streaming generator."""
        context = make_generator_context()
        mock_agent = mocker.Mock()
        mocker.patch(
            "utils.agents.streaming.build_agent",
            return_value=mock_agent,
        )
        mock_agent_gen = mocker.patch(
            "utils.agents.streaming.agent_response_generator",
            return_value=_async_iter(["agent-event"]),
        )

        generator, turn_summary, _artifacts = await retrieve_agent_response_generator(
            responses_params,
            context,
            ENDPOINT_PATH_STREAMING_QUERY,
        )

        events = [event async for event in generator]
        assert events == ["agent-event"]
        assert isinstance(turn_summary, TurnSummary)
        mock_agent_gen.assert_called_once_with(
            mock_agent,
            mocker.ANY,
            responses_params,
            context,
            turn_summary,
            ENDPOINT_PATH_STREAMING_QUERY,
            mocker.ANY,
            image_attachments=None,
        )

    @pytest.mark.asyncio
    async def test_agent_error_raises_http_exception(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
    ) -> None:
        """Test agent inference errors are mapped to HTTPException."""
        context = make_generator_context()
        mocker.patch(
            "utils.agents.streaming.build_agent",
            side_effect=AgentRunError("agent failed"),
        )
        mock_error = mocker.Mock()
        mock_error.model_dump.return_value = {
            "status_code": 500,
            "detail": {"response": "Error", "cause": "agent failed"},
        }
        mocker.patch(
            "utils.agents.error_handler.map_agent_inference_error",
            return_value=mock_error,
        )

        with pytest.raises(HTTPException) as exc_info:
            await retrieve_agent_response_generator(
                responses_params,
                context,
                ENDPOINT_PATH_STREAMING_QUERY,
            )

        assert exc_info.value.status_code == 500


class TestGenerateAgentResponse:
    """Tests for generate_agent_response wrapper."""

    @pytest.mark.asyncio
    async def test_emits_start_and_end_on_success(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
    ) -> None:
        """Test successful stream emits start, inner events, and end."""
        context = make_generator_context()
        turn_summary = TurnSummary()
        turn_summary.token_usage = TokenCounter(input_tokens=3, output_tokens=7)
        background_tasks: list[asyncio.Task[None]] = []

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="Hi"),
                MEDIA_TYPE_JSON,
            )

        consume_mock = mocker.patch("utils.agents.streaming.consume_query_tokens")
        mocker.patch(
            "utils.agents.streaming.get_available_quotas",
            return_value={"daily": 100},
        )
        mocker.patch(
            "utils.agents.streaming.maybe_get_topic_summary",
            new=mocker.AsyncMock(return_value=None),
        )
        store_mock = mocker.patch("utils.agents.streaming.store_query_results")
        mock_config = mocker.Mock()
        mock_config.quota_limiters = []
        mocker.patch("utils.agents.streaming.configuration", mock_config)

        result = [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                turn_summary,
                AgentTurnArtifacts(),
                background_tasks,
                root_span=_dummy_root_span(),
            )
        ]

        assert _sse_event_types(result) == ["start", "token", "end"]
        consume_mock.assert_called_once()
        store_mock.assert_called_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("generate_kwargs", "expected_status", "expected_tokens"),
        [
            ({}, "full", (3, 7)),
            (
                {
                    "context_status": "summarized",
                    "summarization_usage": TokenCounter(
                        input_tokens=640, output_tokens=72, llm_calls=1
                    ),
                },
                "summarized",
                (643, 79),
            ),
        ],
    )
    async def test_end_event_reports_context_status(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        generate_kwargs: dict[str, Any],
        expected_status: str,
        expected_tokens: tuple[int, int],
    ) -> None:
        """Test the end event carries context_status and the token counts.

        The counts include the summarization calls compaction made for the
        request (LCORE-3910). Those were charged when they were made, so the
        turn alone is charged here.
        """
        context = make_generator_context()
        turn_summary = TurnSummary()
        turn_summary.token_usage = TokenCounter(input_tokens=3, output_tokens=7)
        background_tasks: list[asyncio.Task[None]] = []

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="Hi"),
                MEDIA_TYPE_JSON,
            )

        consume_mock = mocker.patch("utils.agents.streaming.consume_query_tokens")
        mocker.patch(
            "utils.agents.streaming.get_available_quotas",
            return_value={"daily": 100},
        )
        mocker.patch(
            "utils.agents.streaming.maybe_get_topic_summary",
            new=mocker.AsyncMock(return_value=None),
        )
        mocker.patch("utils.agents.streaming.store_query_results")
        mock_config = mocker.Mock()
        mock_config.quota_limiters = []
        mocker.patch("utils.agents.streaming.configuration", mock_config)

        result = [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                turn_summary,
                AgentTurnArtifacts(),
                background_tasks,
                **generate_kwargs,
                root_span=_dummy_root_span(),
            )
        ]

        end_events = [
            parsed
            for event in result
            if event.startswith("data: ")
            and (parsed := json.loads(event.removeprefix("data: ").strip()))["event"]
            == "end"
        ]
        assert len(end_events) == 1
        assert end_events[0]["data"]["context_status"] == expected_status
        assert (
            end_events[0]["data"]["input_tokens"],
            end_events[0]["data"]["output_tokens"],
        ) == expected_tokens
        assert consume_mock.call_args.kwargs["token_usage"] == TokenCounter(
            input_tokens=3, output_tokens=7
        )

    @pytest.mark.asyncio
    async def test_end_event_reports_the_runs_compaction(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
    ) -> None:
        """A run whose compaction capability compacted the history ends as summarized.

        The pre-agent path reported a full context; the agent run's deps,
        recorded on the artifacts when the stream ended, say otherwise
        (LCORE-4694).
        """
        context = make_generator_context()
        turn_summary = TurnSummary()
        background_tasks: list[asyncio.Task[None]] = []
        artifacts = AgentTurnArtifacts()
        artifacts.record(mocker.Mock(), AgentRunDeps(context_status="compacted"))

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="Hi"),
                MEDIA_TYPE_JSON,
            )

        mocker.patch("utils.agents.streaming.consume_query_tokens")
        mocker.patch("utils.agents.streaming.get_available_quotas", return_value={})
        mocker.patch(
            "utils.agents.streaming.maybe_get_topic_summary",
            new=mocker.AsyncMock(return_value=None),
        )
        mocker.patch("utils.agents.streaming.store_query_results")
        mock_config = mocker.Mock()
        mock_config.quota_limiters = []
        mocker.patch("utils.agents.streaming.configuration", mock_config)

        result = [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                turn_summary,
                artifacts,
                background_tasks,
                root_span=_dummy_root_span(),
            )
        ]

        end_events = [
            parsed
            for event in result
            if event.startswith("data: ")
            and (parsed := json.loads(event.removeprefix("data: ").strip()))["event"]
            == "end"
        ]
        assert len(end_events) == 1
        assert end_events[0]["data"]["context_status"] == "summarized"

    @pytest.mark.asyncio
    async def test_client_disconnect_is_not_an_interrupt(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        stream_interrupt_mocks: dict[str, Any],
    ) -> None:
        """A cancelled request task is a client that went away: nothing is stored, the entry is removed (LCORE-4735)."""
        context = make_generator_context()

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="partial"),
                MEDIA_TYPE_JSON,
            )
            raise asyncio.CancelledError()

        persist_mock = mocker.patch(
            "utils.agents.streaming.persist_interrupted_turn",
            new=mocker.AsyncMock(),
        )

        with pytest.raises(asyncio.CancelledError):
            [
                event
                async for event in generate_agent_response(
                    inner(),
                    context,
                    responses_params,
                    TurnSummary(),
                    AgentTurnArtifacts(),
                    [],
                    root_span=_dummy_root_span(),
                )
            ]

        persist_mock.assert_not_awaited()
        stream_interrupt_mocks["deregister"].assert_called_once_with(context.request_id)

    @pytest.mark.asyncio
    async def test_inference_error_yields_error_event(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        stream_interrupt_mocks: dict[str, Any],
    ) -> None:
        """Test agent inference errors during streaming yield error SSE events."""
        context = make_generator_context()

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="partial"),
                MEDIA_TYPE_JSON,
            )
            raise ApiException(status=500, reason="quota exceeded")

        mock_error = mocker.Mock()
        mock_error.status_code = 429
        mock_error.detail.response = "Quota exceeded"
        mock_error.detail.cause = "quota exceeded"
        mocker.patch(
            "utils.agents.error_handler.map_agent_inference_error",
            return_value=mock_error,
        )

        result = [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                TurnSummary(),
                AgentTurnArtifacts(),
                [],
                emit_start=False,
                root_span=_dummy_root_span(),
            )
        ]

        assert _sse_event_types(result) == ["token", "error"]
        stream_interrupt_mocks["deregister"].assert_called_once_with(context.request_id)


class TestGenerateAgentResponseOtel:
    """Tests for OTEL instrumentation in generate_agent_response."""

    @pytest.mark.asyncio
    async def test_sets_final_span_attributes_on_success(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that final OTEL attributes are set after successful stream."""
        tracer, exporter = otel
        context = make_generator_context()
        turn_summary = TurnSummary()
        turn_summary.token_usage = TokenCounter(input_tokens=10, output_tokens=5)
        turn_summary.llm_response = "The answer is 42"
        background_tasks: list[asyncio.Task[None]] = []
        root_span = tracer.start_span("streaming_query.handle_request")

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="Hi"),
                MEDIA_TYPE_JSON,
            )

        mocker.patch("utils.agents.streaming.consume_query_tokens")
        mocker.patch(
            "utils.agents.streaming.get_available_quotas",
            return_value={"daily": 100},
        )

        async def topic_summary_with_span(*_args: Any, **_kwargs: Any) -> Optional[str]:
            with tracer.start_as_current_span("topic.summary"):
                return None

        mocker.patch(
            "utils.agents.streaming.maybe_get_topic_summary",
            new=topic_summary_with_span,
        )
        mocker.patch("utils.agents.streaming.store_query_results")
        mock_config = mocker.Mock()
        mock_config.quota_limiters = []
        mocker.patch("utils.agents.streaming.configuration", mock_config)

        [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                turn_summary,
                AgentTurnArtifacts(),
                background_tasks,
                root_span=root_span,
            )
        ]

        spans = exporter.get_finished_spans()
        root = next(s for s in spans if s.name == "streaming_query.handle_request")
        topic = next(s for s in spans if s.name == "topic.summary")
        assert root.context is not None
        assert topic.parent is not None
        assert topic.parent.span_id == root.context.span_id
        assert root.attributes is not None
        assert root.attributes[SpanAttributes.SESSION_ID] == context.conversation_id
        assert root.attributes[SpanAttributes.OUTPUT] == "The answer is 42"
        assert root.attributes[SpanAttributes.COMPACTED] is False
        event_names = [e.name for e in root.events]
        assert SpanEvents.TURN_PERSISTED in event_names
        assert SpanEvents.LLM_RESPONSE_COMPLETED in event_names

    @pytest.mark.asyncio
    async def test_sets_tool_call_span_attributes(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        make_agent_run_result: Callable[..., Any],
        patch_recording_metrics: None,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Tool call OTEL attributes are emitted on the llm.inference span."""
        tracer, exporter = otel
        mocker.patch("utils.agents.streaming.tracer", tracer)
        context = make_generator_context()
        context.inline_rag_context = RAGContext(
            rag_chunks=[
                RAGChunk(content="inline chunk", source="byok", score=0.8),
            ]
        )
        turn_summary = TurnSummary()
        run_result = make_agent_run_result(
            content="Answer",
            response_id="resp-tools-1",
            input_tokens=4,
            output_tokens=2,
        )
        events = [
            PartEndEvent(
                index=0,
                part=NativeToolCallPart(
                    tool_name=WebSearchTool.kind,
                    args={"query": "OpenShift"},
                    tool_call_id="ws-stream-call",
                ),
            ),
            PartStartEvent(
                index=1,
                part=NativeToolReturnPart(
                    tool_name=WebSearchTool.kind,
                    tool_call_id="ws-stream-call",
                    content={"status": "success"},
                ),
            ),
            PartStartEvent(index=2, part=TextPart(content="Answer")),
            AgentRunResultEvent(result=run_result),
        ]
        mock_agent = mocker.Mock()
        mock_agent.run_stream_events.return_value = _mock_run_stream(events)
        mocker.patch(
            "utils.agents.streaming.get_agent_finish_reason",
            return_value=AgentFinishReason.SUCCESS,
        )
        mocker.patch(
            "utils.agents.streaming.deduplicate_referenced_documents",
            side_effect=lambda docs: docs,
        )
        mocker.patch("utils.agents.streaming.captured_output_items", return_value=[])

        [
            event
            async for event in agent_response_generator(
                mock_agent,
                AgentRunDeps(),
                responses_params,
                context,
                turn_summary,
                ENDPOINT_PATH_STREAMING_QUERY,
                AgentTurnArtifacts(),
            )
        ]

        spans = [s for s in exporter.get_finished_spans() if s.name == "llm.inference"]
        assert len(spans) == 1
        span = spans[0]
        assert span.attributes is not None
        assert span.attributes[SpanAttributes.LLM_PROVIDER_ID] == "provider1"
        assert span.attributes[SpanAttributes.LLM_MODEL_ID] == "model1"
        assert span.attributes[SpanAttributes.LLM_USAGE_INPUT_TOKENS] == 4
        assert span.attributes[SpanAttributes.LLM_USAGE_OUTPUT_TOKENS] == 2
        assert SpanAttributes.INFERENCE_TIME in span.attributes
        assert SpanAttributes.TOOL_CALLS in span.attributes
        assert SpanAttributes.TOOL_RESULTS in span.attributes
        assert SpanAttributes.RAG_CHUNKS in span.attributes
        rag_chunks_attr = span.attributes[SpanAttributes.RAG_CHUNKS]
        assert isinstance(rag_chunks_attr, str)
        assert json.loads(rag_chunks_attr) == []
        assert [chunk.content for chunk in turn_summary.rag_chunks] == ["inline chunk"]
        event_names = [e.name for e in span.events]
        assert SpanEvents.LLM_INFERENCE_STARTED in event_names
        assert SpanEvents.LLM_INFERENCE_COMPLETED in event_names
        assert SpanEvents.TOOL_EXECUTION_COMPLETED in event_names
        tool_event = next(
            e for e in span.events if e.name == SpanEvents.TOOL_EXECUTION_COMPLETED
        )
        assert tool_event.attributes is not None
        assert tool_event.attributes["tool.calls"] == WebSearchTool.kind

    @pytest.mark.asyncio
    async def test_span_ended_on_stream_error(
        self,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that span is ended when streaming fails with an error."""
        tracer, exporter = otel
        context = make_generator_context()
        root_span = tracer.start_span("streaming_query.handle_request")

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="partial"),
                MEDIA_TYPE_JSON,
            )
            raise AgentRunError("inference failure")

        [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                TurnSummary(),
                AgentTurnArtifacts(),
                [],
                root_span=root_span,
            )
        ]

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        assert spans[0].name == "streaming_query.handle_request"

    @pytest.mark.asyncio
    async def test_span_ended_on_topic_summary_error(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that span is ended when topic summary generation fails."""
        tracer, exporter = otel
        context = make_generator_context(
            generate_topic_summary=True, conversation_id_in_request=None
        )
        turn_summary = TurnSummary()
        turn_summary.token_usage = TokenCounter(input_tokens=3, output_tokens=7)
        root_span = tracer.start_span("streaming_query.handle_request")

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="ok"),
                MEDIA_TYPE_JSON,
            )

        mocker.patch("utils.agents.streaming.consume_query_tokens")
        mocker.patch(
            "utils.agents.streaming.get_available_quotas",
            return_value={},
        )
        mocker.patch(
            "utils.agents.streaming.maybe_get_topic_summary",
            new=mocker.AsyncMock(
                side_effect=HTTPException(status_code=500, detail="boom")
            ),
        )
        mock_config = mocker.Mock()
        mock_config.quota_limiters = []
        mocker.patch("utils.agents.streaming.configuration", mock_config)

        [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                turn_summary,
                AgentTurnArtifacts(),
                [],
                root_span=root_span,
            )
        ]

        spans = exporter.get_finished_spans()
        assert len(spans) == 1

    @pytest.mark.asyncio
    async def test_span_ended_on_interrupt(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that span is ended when the run is interrupted."""
        tracer, exporter = otel
        context = make_generator_context()
        root_span = tracer.start_span("streaming_query.handle_request")

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="partial"),
                MEDIA_TYPE_JSON,
            )
            raise RunCancelled("The agent run was cancelled.")

        mocker.patch(
            "utils.agents.streaming.persist_interrupted_turn",
            new=mocker.AsyncMock(),
        )

        [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                TurnSummary(),
                AgentTurnArtifacts(),
                [],
                root_span=root_span,
            )
        ]

        spans = exporter.get_finished_spans()
        assert len(spans) == 1


class TestAgentResponseGenerator:
    """Tests for agent_response_generator."""

    @pytest.mark.asyncio
    async def test_streams_token_events_and_updates_summary(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        make_agent_run_result: Callable[..., Any],
        patch_recording_metrics: None,
    ) -> None:
        """Test agent stream maps pydantic-ai events to SSE and updates summary."""
        context = make_generator_context()
        turn_summary = TurnSummary()
        run_result = make_agent_run_result(
            content="Answer",
            response_id="resp-stream-1",
            input_tokens=4,
            output_tokens=2,
        )
        events = [
            PartEndEvent(
                index=0,
                part=NativeToolCallPart(
                    tool_name=WebSearchTool.kind,
                    args={"query": "OpenShift"},
                    tool_call_id="ws-stream-call",
                ),
            ),
            PartStartEvent(
                index=1,
                part=NativeToolReturnPart(
                    tool_name=WebSearchTool.kind,
                    tool_call_id="ws-stream-call",
                    content={"status": "success"},
                ),
            ),
            PartStartEvent(index=2, part=TextPart(content="An")),
            PartDeltaEvent(index=2, delta=TextPartDelta(content_delta="swer")),
            AgentRunResultEvent(result=run_result),
        ]
        mock_agent = mocker.Mock()
        mock_agent.run_stream_events.return_value = _mock_run_stream(events)
        mocker.patch(
            "utils.agents.streaming.get_agent_finish_reason",
            return_value=AgentFinishReason.SUCCESS,
        )
        mocker.patch(
            "utils.agents.streaming.deduplicate_referenced_documents",
            side_effect=lambda docs: docs,
        )

        result = [
            event
            async for event in agent_response_generator(
                mock_agent,
                AgentRunDeps(),
                responses_params,
                context,
                turn_summary,
                ENDPOINT_PATH_STREAMING_QUERY,
                AgentTurnArtifacts(),
            )
        ]

        assert _sse_event_types(result) == [
            "tool_call",
            "tool_result",
            "token",
            "token",
            "turn_complete",
        ]
        assert turn_summary.id == "resp-stream-1"
        assert turn_summary.token_usage.input_tokens == 4
        assert turn_summary.token_usage.output_tokens == 2

    @pytest.mark.asyncio
    async def test_compaction_start_event_precedes_the_tokens(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        make_agent_run_result: Callable[..., Any],
        patch_recording_metrics: None,
    ) -> None:
        """A compaction start event on the run stream becomes the compaction SSE (LCORE-4693)."""
        context = make_generator_context()
        turn_summary = TurnSummary()
        run_result = make_agent_run_result(content="Answer", response_id="resp-c2")
        events = [
            CompactionStartedEvent(message_count=7, target_tokens=500),
            PartStartEvent(index=0, part=TextPart(content="Answer")),
            AgentRunResultEvent(result=run_result),
        ]
        mock_agent = mocker.Mock()
        mock_agent.run_stream_events.return_value = _mock_run_stream(events)
        mocker.patch(
            "utils.agents.streaming.get_agent_finish_reason",
            return_value=AgentFinishReason.SUCCESS,
        )
        mocker.patch(
            "utils.agents.streaming.deduplicate_referenced_documents",
            side_effect=lambda docs: docs,
        )

        result = [
            event
            async for event in agent_response_generator(
                mock_agent,
                AgentRunDeps(),
                responses_params,
                context,
                turn_summary,
                ENDPOINT_PATH_STREAMING_QUERY,
                AgentTurnArtifacts(),
            )
        ]

        assert _sse_event_types(result) == ["compaction", "token", "turn_complete"]
        assert result[0] == stream_compaction_event(context.conversation_id)

    @pytest.mark.asyncio
    async def test_compacted_input_streams_with_prompt_text(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        make_responses_params: Callable[..., ResponsesApiParams],
        make_agent_run_result: Callable[..., Any],
        patch_recording_metrics: None,
    ) -> None:
        """Test compacted explicit input is reduced to the query text for streaming."""
        context = make_generator_context()
        turn_summary = TurnSummary()
        run_result = make_agent_run_result(content="Answer", response_id="resp-c1")
        events = [
            PartStartEvent(index=0, part=TextPart(content="Answer")),
            AgentRunResultEvent(result=run_result),
        ]
        mock_agent = mocker.Mock()
        mock_agent.run_stream_events.return_value = _mock_run_stream(events)
        mocker.patch(
            "utils.agents.streaming.get_agent_finish_reason",
            return_value=AgentFinishReason.SUCCESS,
        )
        mocker.patch(
            "utils.agents.streaming.deduplicate_referenced_documents",
            side_effect=lambda docs: docs,
        )

        explicit = [
            OpenAIResponseMessage(
                role="user", content="Summary of earlier conversation:\nS1"
            ),
            OpenAIResponseMessage(role="user", content="new question"),
        ]
        params = make_responses_params(input_text="ignored").model_copy(
            update={"input": explicit, "omit_conversation": True}
        )

        _ = [
            event
            async for event in agent_response_generator(
                mock_agent,
                AgentRunDeps(),
                params,
                context,
                turn_summary,
                ENDPOINT_PATH_STREAMING_QUERY,
                AgentTurnArtifacts(),
            )
        ]

        assert mock_agent.run_stream_events.call_args[0][0] == "new question"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("compacted", [False, True])
    async def test_streams_with_image_attachments_passes_multimodal_prompt(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        make_responses_params: Callable[..., ResponsesApiParams],
        make_agent_run_result: Callable[..., Any],
        patch_recording_metrics: None,
        compacted: bool,
    ) -> None:
        """Test that image attachments produce a multimodal prompt for streaming.

        A compacted turn is no exception: it streams with the new query and
        the image, rather than being rejected (LCORE-3789).
        """
        context = make_generator_context()
        turn_summary = TurnSummary()
        run_result = make_agent_run_result(
            content="I see a screenshot.",
            response_id="resp-image-stream",
            input_tokens=5,
            output_tokens=3,
        )
        events = [
            PartStartEvent(index=0, part=TextPart(content="I see")),
            PartDeltaEvent(
                index=0, delta=TextPartDelta(content_delta=" a screenshot.")
            ),
            AgentRunResultEvent(result=run_result),
        ]
        mock_agent = mocker.Mock()
        mock_agent.run_stream_events.return_value = _mock_run_stream(events)
        mocker.patch(
            "utils.agents.streaming.get_agent_finish_reason",
            return_value=AgentFinishReason.SUCCESS,
        )
        mocker.patch(
            "utils.agents.streaming.deduplicate_referenced_documents",
            side_effect=lambda docs: docs,
        )

        image_data = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 10).decode()
        image_attachment = QueryAttachment(
            attachment_type="image",
            content=image_data,
            content_type="image/jpeg",
        )
        params = make_responses_params(input_text="describe this")
        if compacted:
            explicit = [
                OpenAIResponseMessage(
                    role="user", content="Summary of earlier conversation:\nS1"
                ),
                OpenAIResponseMessage(role="user", content="describe this"),
            ]
            params = params.model_copy(
                update={"input": explicit, "omit_conversation": True}
            )

        _ = [
            event
            async for event in agent_response_generator(
                mock_agent,
                AgentRunDeps(),
                params,
                context,
                turn_summary,
                ENDPOINT_PATH_STREAMING_QUERY,
                AgentTurnArtifacts(),
                image_attachments=[image_attachment],
            )
        ]

        prompt_arg = mock_agent.run_stream_events.call_args[0][0]
        assert isinstance(prompt_arg, list)
        assert prompt_arg[0] == "describe this"
        assert isinstance(prompt_arg[1], ImageUrl)
        assert prompt_arg[1].url == f"data:image/jpeg;base64,{image_data}"

    @pytest.mark.asyncio
    async def test_non_success_finish_reason_yields_error_event(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        make_agent_run_result: Callable[..., Any],
        patch_recording_metrics: None,
    ) -> None:
        """Test non-success finish reason emits error SSE after stream completes."""
        context = make_generator_context()
        turn_summary = TurnSummary()
        run_result = make_agent_run_result(finish_reason="length")
        mock_agent = mocker.Mock()
        mock_agent.run_stream_events.return_value = _mock_run_stream(
            [AgentRunResultEvent(result=run_result)]
        )
        mocker.patch(
            "utils.agents.streaming.get_agent_finish_reason",
            return_value=AgentFinishReason.LENGTH,
        )
        mock_error = PromptTooLongResponse(model=responses_params.model)
        mocker.patch(
            "utils.agents.streaming.get_finish_reason_error",
            return_value=mock_error,
        )
        mocker.patch(
            "utils.agents.streaming.deduplicate_referenced_documents",
            side_effect=lambda docs: docs,
        )

        result = [
            event
            async for event in agent_response_generator(
                mock_agent,
                AgentRunDeps(),
                responses_params,
                context,
                turn_summary,
                ENDPOINT_PATH_STREAMING_QUERY,
                AgentTurnArtifacts(),
            )
        ]

        assert any('"event": "error"' in item for item in result)

    @pytest.mark.asyncio
    async def test_no_run_result_logs_and_returns_early(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
    ) -> None:
        """Test missing AgentRunResultEvent skips post-stream processing."""
        context = make_generator_context()
        turn_summary = TurnSummary()
        mock_agent = mocker.Mock()
        mock_agent.run_stream_events.return_value = _mock_run_stream(
            [PartStartEvent(index=0, part=TextPart(content="partial"))]
        )

        result = [
            event
            async for event in agent_response_generator(
                mock_agent,
                AgentRunDeps(),
                responses_params,
                context,
                turn_summary,
                ENDPOINT_PATH_STREAMING_QUERY,
                AgentTurnArtifacts(),
            )
        ]

        assert len(result) == 1
        assert turn_summary.token_usage.input_tokens == 0


class TestInterruptPartialTokenAccumulation:
    """Tests verifying real partial-text accumulation through the streaming pipeline on interrupt."""

    @pytest.mark.asyncio
    async def test_interrupt_accumulates_partial_tokens_and_persists(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
    ) -> None:
        """Interrupt mid-stream through agent_response_generator and verify partial content is accumulated, repaired, and persisted."""
        context = make_generator_context()
        turn_summary = TurnSummary()
        background_tasks: list[asyncio.Task[None]] = []

        events_before_cancel = [
            PartStartEvent(index=0, part=TextPart(content="Hello")),
            PartDeltaEvent(index=0, delta=TextPartDelta(content_delta=" world")),
        ]

        def _cancelling_run_stream(
            events: list[Any],
        ) -> Any:
            async def _event_stream() -> AsyncIterator[Any]:
                for event in events:
                    yield event
                raise RunCancelled("The agent run was cancelled.")

            class _Ctx:
                """Async context manager whose run is cancelled after the events."""

                async def __aenter__(self) -> AsyncIterator[Any]:
                    return _event_stream()

                async def __aexit__(self, *_args: object) -> None:
                    return None

            return _Ctx()

        mock_agent = mocker.Mock()
        mock_agent.run_stream_events.return_value = _cancelling_run_stream(
            events_before_cancel
        )

        persist_mock = mocker.patch(
            "utils.agents.streaming.persist_interrupted_turn",
            new=mocker.AsyncMock(),
        )

        inner = agent_response_generator(
            mock_agent,
            AgentRunDeps(),
            responses_params,
            context,
            turn_summary,
            ENDPOINT_PATH_STREAMING_QUERY,
            AgentTurnArtifacts(),
        )

        result = [
            event
            async for event in generate_agent_response(
                inner,
                context,
                responses_params,
                turn_summary,
                AgentTurnArtifacts(),
                background_tasks,
                root_span=_dummy_root_span(),
            )
        ]

        event_types = _sse_event_types(result)
        assert event_types == ["start", "token", "token", "token", "interrupted"]

        assert turn_summary.partial_tokens == ["Hello", " world"]

        assert "Hello world" in turn_summary.llm_response
        assert INTERRUPTED_RESPONSE_MESSAGE in turn_summary.llm_response

        persist_mock.assert_awaited_once()

        token_events = [
            json.loads(e.removeprefix("data: ").strip())
            for e in result
            if e.startswith("data: ")
            and json.loads(e.removeprefix("data: ").strip())["event"] == "token"
        ]
        chunk_ids = [t["data"]["id"] for t in token_events]
        num_chunks = len(chunk_ids)
        assert chunk_ids == sorted(chunk_ids), "chunk_ids must be monotonically ordered"
        assert all(cid >= 0 for cid in chunk_ids), "all chunk_ids must be non-negative"
        assert num_chunks == len(
            set(chunk_ids)
        ), "chunk_ids must not contain duplicates"
        assert chunk_ids[-1] == num_chunks - 1

    @pytest.mark.asyncio
    async def test_interrupt_with_no_tokens_uses_zero_chunk_id(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
    ) -> None:
        """Interrupt before any tokens are emitted; interrupt suffix should use chunk_id 0."""
        context = make_generator_context()
        turn_summary = TurnSummary()
        background_tasks: list[asyncio.Task[None]] = []

        async def inner() -> AsyncIterator[str]:
            raise RunCancelled("The agent run was cancelled.")
            yield ""  # pragma: no cover

        persist_mock = mocker.patch(
            "utils.agents.streaming.persist_interrupted_turn",
            new=mocker.AsyncMock(),
        )

        result = [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                turn_summary,
                AgentTurnArtifacts(),
                background_tasks,
                root_span=_dummy_root_span(),
            )
        ]

        token_events = [
            json.loads(e.removeprefix("data: ").strip())
            for e in result
            if e.startswith("data: ")
            and json.loads(e.removeprefix("data: ").strip())["event"] == "token"
        ]
        assert len(token_events) == 1
        assert token_events[0]["data"]["id"] == 0

        persist_mock.assert_awaited_once()


def _sse_event_types(events: list[str]) -> list[str]:
    """Extract SSE event types from serialized stream lines."""
    types: list[str] = []
    for line in events:
        if not line.startswith("data: "):
            continue
        parsed = json.loads(line.removeprefix("data: ").strip())
        types.append(parsed["event"])
    return types


async def _async_iter(items: list[str]) -> AsyncIterator[str]:
    """Yield a fixed list as an async iterator."""
    for item in items:
        yield item


def _mock_run_stream(
    events: list[Any],
) -> Any:
    """Build an async context manager that yields pydantic-ai stream events."""

    async def _event_stream() -> AsyncIterator[Any]:
        for event in events:
            yield event

    class _RunStreamCtx:
        """Minimal async context manager matching agent.run_stream_events."""

        async def __aenter__(self) -> AsyncIterator[Any]:
            return _event_stream()

        async def __aexit__(self, *_args: object) -> None:
            return None

    return _RunStreamCtx()


class TestCompactedTurnPersistence:
    """Compacted-mode turn persistence (LCORE-3883).

    In compacted mode the ``conversation`` parameter is not sent, so OGX does
    not store the turn and lightspeed-stack must append it explicitly. These
    tests assert against the conversation items that actually land, not against
    the arguments of a mocked helper.
    """

    @staticmethod
    def _patch_finalizers(mocker: MockerFixture) -> None:
        """Stub the post-stream finalization the persistence test does not exercise."""
        mocker.patch("utils.agents.streaming.consume_query_tokens")
        mocker.patch(
            "utils.agents.streaming.get_available_quotas", return_value={"daily": 1}
        )
        mocker.patch(
            "utils.agents.streaming.maybe_get_topic_summary",
            new=mocker.AsyncMock(return_value=None),
        )
        mocker.patch("utils.agents.streaming.store_query_results")
        mock_config = mocker.Mock()
        mock_config.quota_limiters = []
        mocker.patch("utils.agents.streaming.configuration", mock_config)

    @pytest.mark.asyncio
    async def test_compacted_success_appends_turn_to_conversation(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        make_responses_params: Callable[..., ResponsesApiParams],
    ) -> None:
        """A completed compacted stream writes the user turn and the LLM output."""
        context = make_generator_context()
        compacted_params = make_responses_params(omit_conversation=True)
        stored = capture_conversation_writes(context)
        self._patch_finalizers(mocker)

        turn_summary = TurnSummary()
        turn_summary.token_usage = TokenCounter(input_tokens=1, output_tokens=1)
        turn_summary.output_items = [
            OpenAIResponseMessage(role="assistant", content="The answer.")
        ]

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="The answer."),
                MEDIA_TYPE_JSON,
            )

        events = [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                compacted_params,
                turn_summary,
                AgentTurnArtifacts(),
                [],
                turn=PendingTurn.for_request(
                    context.client, compacted_params, "the original question"
                ),
                root_span=_dummy_root_span(),
            )
        ]

        assert _sse_event_types(events) == ["start", "token", "end"]
        texts = [str(item) for item in stored]
        assert len(stored) == 2, f"expected user turn + output, got {texts}"
        assert any("the original question" in t for t in texts)
        assert any("The answer." in t for t in texts)

    @pytest.mark.asyncio
    async def test_non_compacted_success_does_not_append_turn(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
    ) -> None:
        """Without compaction OGX stores the turn, so we must not duplicate it."""
        context = make_generator_context()
        stored = capture_conversation_writes(context)
        self._patch_finalizers(mocker)

        turn_summary = TurnSummary()
        turn_summary.token_usage = TokenCounter(input_tokens=1, output_tokens=1)

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="Hi"), MEDIA_TYPE_JSON
            )

        _ = [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                turn_summary,
                AgentTurnArtifacts(),
                [],
                root_span=_dummy_root_span(),
            )
        ]

        assert stored == []

    @pytest.mark.asyncio
    async def test_settled_turn_is_not_stored_again_at_the_end_of_the_stream(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        make_responses_params: Callable[..., ResponsesApiParams],
    ) -> None:
        """The owner alone keeps the end of the stream from storing a second turn.

        The guard shared with the interrupt path is open here, so the end of
        the stream does try to store the turn. The turn has been stored by
        then, and its owner stores it once.
        """
        context = make_generator_context()
        compacted_params = make_responses_params(omit_conversation=True)
        stored = capture_conversation_writes(context)
        self._patch_finalizers(mocker)
        turn = PendingTurn.for_request(
            context.client, compacted_params, "the original question"
        )
        await turn.store_interrupted("The ans")

        turn_summary = TurnSummary()
        turn_summary.token_usage = TokenCounter(input_tokens=1, output_tokens=1)
        turn_summary.output_items = [
            OpenAIResponseMessage(role="assistant", content="The answer.")
        ]

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="x"), MEDIA_TYPE_JSON
            )

        _ = [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                compacted_params,
                turn_summary,
                AgentTurnArtifacts(),
                [],
                turn=turn,
                root_span=_dummy_root_span(),
            )
        ]

        texts = [str(item) for item in stored]
        assert len(stored) == 2, f"expected the interrupted turn only, got {texts}"
        assert "The ans" in texts[1]
        assert "The answer." not in texts[1]

    @pytest.mark.asyncio
    async def test_persistence_failure_does_not_fail_the_stream(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        make_responses_params: Callable[..., ResponsesApiParams],
    ) -> None:
        """The client keeps its answer even when the conversation write fails."""
        context = make_generator_context()
        compacted_params = make_responses_params(omit_conversation=True)
        self._patch_finalizers(mocker)

        async def _boom(_conversation_id: str, **_: Any) -> None:
            raise RuntimeError("conversation store unavailable")

        context.client.items.create = _boom

        turn_summary = TurnSummary()
        turn_summary.token_usage = TokenCounter(input_tokens=1, output_tokens=1)
        turn_summary.output_items = [
            OpenAIResponseMessage(role="assistant", content="A")
        ]

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="A"), MEDIA_TYPE_JSON
            )

        events = [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                compacted_params,
                turn_summary,
                AgentTurnArtifacts(),
                [],
                turn=PendingTurn.for_request(context.client, compacted_params, "q"),
                root_span=_dummy_root_span(),
            )
        ]

        assert _sse_event_types(events) == ["start", "token", "end"]


class TestStreamRegistration:
    """The run gets the context's token and leaves the registry at its end (LCORE-4733)."""

    @pytest.mark.asyncio
    async def test_agent_response_generator_passes_the_context_token_to_the_run(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        make_agent_run_result: Callable[..., Any],
    ) -> None:
        """The token of the request context is the one the agent run gets."""
        context = make_generator_context()
        events = [
            PartStartEvent(index=0, part=TextPart(content="Answer")),
            AgentRunResultEvent(
                result=make_agent_run_result(input_tokens=1, output_tokens=2)
            ),
        ]
        mock_agent = mocker.Mock()
        mock_agent.run_stream_events.return_value = _mock_run_stream(events)
        mocker.patch(
            "utils.agents.streaming.get_agent_finish_reason",
            return_value=AgentFinishReason.SUCCESS,
        )
        mocker.patch(
            "utils.agents.streaming.deduplicate_referenced_documents",
            side_effect=lambda docs: docs,
        )
        mocker.patch("utils.agents.streaming.captured_output_items", return_value=[])

        [
            event
            async for event in agent_response_generator(
                mock_agent,
                AgentRunDeps(),
                responses_params,
                context,
                TurnSummary(),
                ENDPOINT_PATH_STREAMING_QUERY,
                AgentTurnArtifacts(),
            )
        ]

        passed = mock_agent.run_stream_events.call_args.kwargs["cancellation_token"]
        assert passed is context.cancellation_token

    @staticmethod
    def _patch_completion(mocker: MockerFixture) -> None:
        """Patch what the end of a stream touches, as the other wrapper tests do."""
        mocker.patch("utils.agents.streaming.consume_query_tokens")
        mocker.patch("utils.agents.streaming.get_available_quotas", return_value={})
        mocker.patch(
            "utils.agents.streaming.maybe_get_topic_summary",
            new=mocker.AsyncMock(return_value=None),
        )
        mocker.patch("utils.agents.streaming.store_query_results")
        mock_config = mocker.Mock()
        mock_config.quota_limiters = []
        mocker.patch("utils.agents.streaming.configuration", mock_config)

    @pytest.mark.asyncio
    async def test_deregisters_at_the_end(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        stream_interrupt_mocks: dict[str, Any],
    ) -> None:
        """The entry the handler registered is gone once the stream ran to its end."""
        context = make_generator_context()
        self._patch_completion(mocker)
        turn_summary = TurnSummary()
        turn_summary.token_usage = TokenCounter(input_tokens=3, output_tokens=7)

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="Hi"), MEDIA_TYPE_JSON
            )

        stream = generate_agent_response(
            inner(),
            context,
            responses_params,
            turn_summary,
            AgentTurnArtifacts(),
            [],
            root_span=_dummy_root_span(),
        )

        first = await anext(stream)

        assert _sse_event_types([first]) == ["start"]
        stream_interrupt_mocks["deregister"].assert_not_called()

        rest = [event async for event in stream]

        assert _sse_event_types(rest) == ["token", "end"]
        stream_interrupt_mocks["deregister"].assert_called_once_with(context.request_id)

    @pytest.mark.asyncio
    async def test_deregisters_when_the_client_leaves_after_the_start_event(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        stream_interrupt_mocks: dict[str, Any],
    ) -> None:
        """A client that goes away right after the start event leaves no entry behind."""
        context = make_generator_context()

        async def inner() -> AsyncIterator[str]:
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="Hi"), MEDIA_TYPE_JSON
            )

        stream = generate_agent_response(
            inner(),
            context,
            responses_params,
            TurnSummary(),
            AgentTurnArtifacts(),
            [],
            root_span=_dummy_root_span(),
        )
        await anext(stream)

        await stream.aclose()

        stream_interrupt_mocks["deregister"].assert_called_once_with(context.request_id)


class TestRunCancelledFinalization:
    """An interrupt ends the run with RunCancelled, and the request finishes the turn (LCORE-4734)."""

    @staticmethod
    def _cancelled(*texts: str) -> RunCancelled:
        """Build the exception pydantic-ai raises for a cancelled run with these text parts."""
        messages = [ModelResponse(parts=[TextPart(content=text)]) for text in texts]
        return RunCancelled("The agent run was cancelled.", messages=messages)

    @pytest.mark.asyncio
    async def test_mid_stream_interrupt_finishes_the_turn(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
        stream_interrupt_mocks: dict[str, Any],
    ) -> None:
        """The projected text is repaired, persisted once, and the stream ends with interrupted."""
        context = make_generator_context()
        turn_summary = TurnSummary()
        cancelled = self._cancelled("**partial")

        async def inner() -> AsyncIterator[str]:
            turn_summary.partial_tokens.append("**partial")
            yield serialize_event(
                TokenStreamPayload.create(chunk_id=0, token="**partial"),
                MEDIA_TYPE_JSON,
            )
            raise cancelled

        persist_mock = mocker.patch(
            "utils.agents.streaming.persist_interrupted_turn",
            new=mocker.AsyncMock(),
        )

        result = [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                turn_summary,
                AgentTurnArtifacts(),
                [],
                root_span=_dummy_root_span(),
            )
        ]

        assert _sse_event_types(result) == ["start", "token", "token", "interrupted"]
        full_text, suffix = build_interrupted_response(["**partial"])
        last_token = json.loads(result[2].removeprefix("data: "))["data"]
        assert last_token["token"] == suffix
        assert turn_summary.llm_response == full_text
        persist_mock.assert_awaited_once()
        # Text was released, so a shield passed the question: stored unmarked.
        assert persist_mock.await_args.kwargs["blocked"] is False
        stream_interrupt_mocks["deregister"].assert_called_once_with(context.request_id)

    @pytest.mark.asyncio
    async def test_interrupt_before_any_text_is_still_an_interrupt(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
    ) -> None:
        """No model text yet: the client gets the indicator alone and the interrupted event."""
        context = make_generator_context()
        turn_summary = TurnSummary()

        async def inner() -> AsyncIterator[str]:
            raise RunCancelled("The agent run was cancelled.")
            yield ""  # pragma: no cover

        persist_mock = mocker.patch(
            "utils.agents.streaming.persist_interrupted_turn",
            new=mocker.AsyncMock(),
        )

        result = [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                turn_summary,
                AgentTurnArtifacts(),
                [],
                root_span=_dummy_root_span(),
            )
        ]

        assert _sse_event_types(result) == ["start", "token", "interrupted"]
        token = json.loads(result[1].removeprefix("data: "))["data"]
        assert token == {"id": 0, "token": INTERRUPTED_INDICATOR}
        assert turn_summary.llm_response == INTERRUPTED_INDICATOR
        persist_mock.assert_awaited_once()
        # No shield is known to have passed the question: stored blocked (LCORE-4604).
        assert persist_mock.await_args.kwargs["blocked"] is True

    @pytest.mark.asyncio
    async def test_text_the_run_completed_but_never_streamed_is_sent_with_the_indicator(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
    ) -> None:
        """Text that only exists in the cancelled run's messages reaches the client and the store."""
        context = make_generator_context()
        turn_summary = TurnSummary()

        async def inner() -> AsyncIterator[str]:
            raise self._cancelled("finished part")
            yield ""  # pragma: no cover

        mocker.patch(
            "utils.agents.streaming.persist_interrupted_turn", new=mocker.AsyncMock()
        )

        result = [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                turn_summary,
                AgentTurnArtifacts(),
                [],
                root_span=_dummy_root_span(),
            )
        ]

        token = json.loads(result[1].removeprefix("data: "))["data"]["token"]
        assert token == "finished part" + INTERRUPTED_INDICATOR
        assert turn_summary.llm_response == "finished part" + INTERRUPTED_INDICATOR

    @pytest.mark.asyncio
    async def test_interrupt_is_not_reported_as_an_error(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
    ) -> None:
        """RunCancelled is an AgentRunError, but it must not take the error path."""
        context = make_generator_context()

        async def inner() -> AsyncIterator[str]:
            raise RunCancelled("The agent run was cancelled.")
            yield ""  # pragma: no cover

        mocker.patch(
            "utils.agents.streaming.persist_interrupted_turn", new=mocker.AsyncMock()
        )
        map_error = mocker.patch("utils.agents.streaming.map_agent_inference_error")

        result = [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                TurnSummary(),
                AgentTurnArtifacts(),
                [],
                root_span=_dummy_root_span(),
            )
        ]

        assert "error" not in _sse_event_types(result)
        map_error.assert_not_called()

    @pytest.mark.asyncio
    async def test_usage_of_the_model_calls_that_completed_is_charged(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
    ) -> None:
        """What the run completed before the interrupt is charged like a finished turn (LCORE-4738)."""
        context = make_generator_context()
        turn_summary = TurnSummary()
        cancelled = RunCancelled(
            "The agent run was cancelled.",
            usage=RunUsage(requests=1, input_tokens=5, output_tokens=3),
        )

        async def inner() -> AsyncIterator[str]:
            raise cancelled
            yield ""  # pragma: no cover

        mocker.patch(
            "utils.agents.streaming.persist_interrupted_turn", new=mocker.AsyncMock()
        )
        consume = mocker.patch("utils.agents.streaming.consume_query_tokens")

        [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                turn_summary,
                AgentTurnArtifacts(),
                [],
                root_span=_dummy_root_span(),
            )
        ]

        assert (
            turn_summary.token_usage.input_tokens,
            turn_summary.token_usage.output_tokens,
        ) == (5, 3)
        consume.assert_called_once_with(
            user_id=context.user_id,
            model_id=responses_params.model,
            token_usage=turn_summary.token_usage,
        )

    @pytest.mark.asyncio
    async def test_interrupt_before_any_completed_model_call_charges_nothing(
        self,
        mocker: MockerFixture,
        make_generator_context: Callable[..., ResponseGeneratorContext],
        responses_params: ResponsesApiParams,
    ) -> None:
        """No completed model call, no charge."""
        context = make_generator_context()
        turn_summary = TurnSummary()

        async def inner() -> AsyncIterator[str]:
            raise RunCancelled("The agent run was cancelled.")
            yield ""  # pragma: no cover

        mocker.patch(
            "utils.agents.streaming.persist_interrupted_turn", new=mocker.AsyncMock()
        )
        consume = mocker.patch("utils.agents.streaming.consume_query_tokens")

        [
            event
            async for event in generate_agent_response(
                inner(),
                context,
                responses_params,
                turn_summary,
                AgentTurnArtifacts(),
                [],
                root_span=_dummy_root_span(),
            )
        ]

        consume.assert_not_called()
        assert (
            turn_summary.token_usage.input_tokens,
            turn_summary.token_usage.output_tokens,
        ) == (0, 0)
