"""Unit tests for the OpenTelemetry spans emitted by AG-UI agent runs."""

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any, Final

import pytest
from ag_ui.core import (
    BaseEvent,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    ToolCallStartEvent,
)
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import StatusCode
from pydantic_ai import RunUsage
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import ModelResponse, TextPart
from pytest_mock import MockerFixture, MockType

from agui.run_stream import run_agui_stream
from agui.run_tracing import (
    AGUIRunSpans,
    extract_latest_user_input,
    root_span_attributes,
)
from models.api.requests.agui import AGUIRunAgentInput
from utils.otel_tracing import SpanAttributes

USER_ID: Final[str] = "user-1"
PROVIDER_ID: Final[str] = "openai"
MODEL_ID: Final[str] = "gpt-5.2"
THREAD_ID: Final[str] = "thread-1"
RUN_ID: Final[str] = "run-1"


def _run_input(messages: list[dict[str, Any]]) -> AGUIRunAgentInput:
    """Build an AG-UI run input with the given messages."""
    return AGUIRunAgentInput.model_validate(
        {
            "threadId": THREAD_ID,
            "runId": RUN_ID,
            "state": None,
            "messages": messages,
            "tools": [],
            "context": [],
        }
    )


def _tool_call(tool_call_id: str, name: str) -> ToolCallStartEvent:
    """Build a tool call start event."""
    return ToolCallStartEvent(tool_call_id=tool_call_id, tool_call_name=name)


def _fake_adapter(
    mocker: MockerFixture, events: list[BaseEvent], run_result: Any
) -> MockType:
    """Build an adapter whose stream yields ``events`` then calls ``on_complete``."""
    adapter = mocker.Mock()

    def run_stream(
        on_complete: Callable[[Any], None], **_kwargs: Any
    ) -> AsyncIterator[BaseEvent]:
        async def generate() -> AsyncIterator[BaseEvent]:
            for event in events:
                yield event
            if run_result is not None:
                on_complete(run_result)

        return generate()

    adapter.run_stream.side_effect = run_stream
    return adapter


def _run_result(mocker: MockerFixture) -> MockType:
    """Build a completed agent run result with fixed usage and output."""
    run_result = mocker.Mock()
    run_result.usage.input_tokens = 11
    run_result.usage.output_tokens = 7
    run_result.response.text = "the answer"
    return run_result


async def _drain(
    mocker: MockerFixture,
    otel: tuple[Any, InMemorySpanExporter],
    events: list[BaseEvent],
    run_result: Any,
) -> dict[str, ReadableSpan]:
    """Run a traced AG-UI stream to completion and return spans by name."""
    tracer, exporter = otel
    mocker.patch("agui.run_tracing.tracer", tracer)
    mocker.patch("agui.run_stream.record_run_token_usage")
    mocker.patch("agui.run_stream.record_run_persistence")
    adapter = _fake_adapter(mocker, events, run_result)
    root_span = tracer.start_span("agui.handle_request")

    stream = run_agui_stream(
        adapter,
        user_id=USER_ID,
        provider_id=PROVIDER_ID,
        model_id=MODEL_ID,
        resolved_run=None,
        root_span=root_span,
    )
    received = [event async for event in stream]

    assert received == events
    return {span.name: span for span in exporter.get_finished_spans()}


class TestExtractLatestUserInput:
    """Tests for ``extract_latest_user_input``."""

    def test_returns_latest_user_text(self) -> None:
        """The most recent user message wins over earlier ones."""
        run_input = _run_input(
            [
                {"id": "1", "role": "user", "content": "first"},
                {"id": "2", "role": "assistant", "content": "reply"},
                {"id": "3", "role": "user", "content": "second"},
            ]
        )

        assert extract_latest_user_input(run_input) == "second"

    def test_joins_text_parts_and_skips_other_content(self) -> None:
        """Multimodal content keeps only its text parts."""
        run_input = _run_input(
            [
                {
                    "id": "1",
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "look at "},
                        {
                            "type": "image",
                            "source": {"type": "url", "value": "https://x/y.png"},
                        },
                        {"type": "text", "text": "this"},
                    ],
                }
            ]
        )

        assert extract_latest_user_input(run_input) == "look at this"

    def test_returns_empty_without_user_message(self) -> None:
        """No user message yields an empty input."""
        run_input = _run_input([{"id": "1", "role": "assistant", "content": "hi"}])

        assert extract_latest_user_input(run_input) == ""


def test_root_span_attributes_anonymize_user() -> None:
    """Root attributes carry the anonymized user, latest input, and thread id."""
    run_input = _run_input([{"id": "1", "role": "user", "content": "Hello"}])

    attributes = root_span_attributes(USER_ID, run_input)

    assert str(attributes[SpanAttributes.USER_ID]).startswith("[hash:")
    assert attributes[SpanAttributes.INPUT] == "Hello"
    assert attributes[SpanAttributes.SESSION_ID] == THREAD_ID


@pytest.mark.asyncio
async def test_stream_emits_nested_spans_with_attributes(
    mocker: MockerFixture, otel: tuple[Any, InMemorySpanExporter]
) -> None:
    """A completed run emits root > agui.execute > llm.inference with attributes."""
    events: list[BaseEvent] = [
        RunStartedEvent(thread_id=THREAD_ID, run_id=RUN_ID),
        _tool_call("c1", "search_docs"),
        _tool_call("c2", "get_pods"),
        _tool_call("c3", "search_docs"),
        RunFinishedEvent(thread_id=THREAD_ID, run_id=RUN_ID),
    ]

    spans = await _drain(mocker, otel, events, _run_result(mocker))

    assert set(spans) == {"agui.handle_request", "agui.execute", "llm.inference"}
    root = spans["agui.handle_request"]
    execute = spans["agui.execute"]
    inference = spans["llm.inference"]
    assert root.parent is None
    assert execute.parent is not None
    assert root.context is not None
    assert execute.parent.span_id == root.context.span_id
    assert inference.parent is not None
    assert execute.context is not None
    assert inference.parent.span_id == execute.context.span_id

    execute_attrs = dict(execute.attributes or {})
    assert execute_attrs["tool.calls.count"] == 3
    assert execute_attrs["tool.calls.names"] == "get_pods,search_docs"
    assert execute_attrs["response.output"] == "the answer"
    assert [e.name for e in execute.events] == ["tool.execution.completed"]

    inference_attrs = dict(inference.attributes or {})
    assert inference_attrs["llm.model.id"] == MODEL_ID
    assert inference_attrs["llm.provider.id"] == PROVIDER_ID
    assert inference_attrs["llm.usage.input_tokens"] == 11
    assert inference_attrs["llm.usage.output_tokens"] == 7
    assert [e.name for e in inference.events] == [
        "llm.inference.started",
        "llm.inference.completed",
    ]


@pytest.mark.asyncio
async def test_stream_without_tool_calls_omits_tool_attributes(
    mocker: MockerFixture, otel: tuple[Any, InMemorySpanExporter]
) -> None:
    """A run with no tool calls records no tool attributes or events."""
    events: list[BaseEvent] = [RunStartedEvent(thread_id=THREAD_ID, run_id=RUN_ID)]

    spans = await _drain(mocker, otel, events, _run_result(mocker))

    execute = spans["agui.execute"]
    assert "tool.calls.count" not in dict(execute.attributes or {})
    assert not execute.events


@pytest.mark.asyncio
async def test_run_error_marks_spans_failed_and_still_ends_them(
    mocker: MockerFixture, otel: tuple[Any, InMemorySpanExporter]
) -> None:
    """A RunErrorEvent sets ERROR status on all spans; they still end."""
    events: list[BaseEvent] = [
        RunStartedEvent(thread_id=THREAD_ID, run_id=RUN_ID),
        RunErrorEvent(message="model exploded"),
    ]

    spans = await _drain(mocker, otel, events, None)

    assert set(spans) == {"agui.handle_request", "agui.execute", "llm.inference"}
    for span in spans.values():
        assert span.status.status_code == StatusCode.ERROR
        assert span.status.description == "model exploded"
    assert "llm.usage.input_tokens" not in dict(spans["llm.inference"].attributes or {})


def _run_spans(tracer: Any) -> AGUIRunSpans:
    """Build ``AGUIRunSpans`` under a fresh root span."""
    return AGUIRunSpans(
        tracer.start_span("agui.handle_request"),
        provider_id=PROVIDER_ID,
        model_id=MODEL_ID,
    )


@pytest.mark.asyncio
async def test_early_close_closes_inner_stream_and_ends_spans(
    mocker: MockerFixture, otel: tuple[Any, InMemorySpanExporter]
) -> None:
    """Closing the stream early (client disconnect) closes the run and ends spans."""
    tracer, exporter = otel
    mocker.patch("agui.run_tracing.tracer", tracer)
    inner_closed = False

    async def inner() -> AsyncIterator[BaseEvent]:
        nonlocal inner_closed
        try:
            yield RunStartedEvent(thread_id=THREAD_ID, run_id=RUN_ID)
            yield RunFinishedEvent(thread_id=THREAD_ID, run_id=RUN_ID)
        finally:
            inner_closed = True

    stream = _run_spans(tracer).trace_stream(inner())
    await anext(stream)
    await stream.aclose()  # type: ignore[attr-defined]

    assert inner_closed
    names = {span.name for span in exporter.get_finished_spans()}
    assert names == {"agui.handle_request", "agui.execute", "llm.inference"}


@pytest.mark.asyncio
async def test_failed_inner_close_is_logged_and_spans_still_end(
    mocker: MockerFixture, otel: tuple[Any, InMemorySpanExporter]
) -> None:
    """A failure while closing the run is logged, not raised; spans still end."""
    tracer, exporter = otel
    mocker.patch("agui.run_tracing.tracer", tracer)
    log_exception = mocker.patch("agui.run_tracing.logger.exception")

    async def inner() -> AsyncIterator[BaseEvent]:
        try:
            yield RunStartedEvent(thread_id=THREAD_ID, run_id=RUN_ID)
            yield RunFinishedEvent(thread_id=THREAD_ID, run_id=RUN_ID)
        finally:
            raise RuntimeError("teardown failed")

    stream = _run_spans(tracer).trace_stream(inner())
    await anext(stream)
    await stream.aclose()  # type: ignore[attr-defined]

    log_exception.assert_called_once_with("Failed to close the AG-UI run stream")
    names = {span.name for span in exporter.get_finished_spans()}
    assert names == {"agui.handle_request", "agui.execute", "llm.inference"}


@pytest.mark.asyncio
async def test_stream_without_aclose_is_left_alone(
    mocker: MockerFixture, otel: tuple[Any, InMemorySpanExporter]
) -> None:
    """A plain async iterator without ``aclose`` is iterated and spans end."""
    tracer, exporter = otel
    mocker.patch("agui.run_tracing.tracer", tracer)

    class PlainIterator:
        """Async iterator with no ``aclose`` method."""

        def __init__(self) -> None:
            """Hold a single event to yield."""
            self._events = [RunStartedEvent(thread_id=THREAD_ID, run_id=RUN_ID)]

        def __aiter__(self) -> "PlainIterator":
            """Return self as the iterator."""
            return self

        async def __anext__(self) -> BaseEvent:
            """Return the next event or stop."""
            if not self._events:
                raise StopAsyncIteration
            return self._events.pop()

    received = [e async for e in _run_spans(tracer).trace_stream(PlainIterator())]

    assert len(received) == 1
    assert len(exporter.get_finished_spans()) == 3


def test_cancelled_run_without_response_records_usage_only(
    mocker: MockerFixture, otel: tuple[Any, InMemorySpanExporter]
) -> None:
    """A run cancelled before any model response records usage but no output.

    ``RunCancelled.response`` raises ``ValueError`` when no model response
    exists yet; recording must not raise, or it would also skip the token
    accounting and persistence that follow it.
    """
    tracer, exporter = otel
    mocker.patch("agui.run_tracing.tracer", tracer)
    run_spans = _run_spans(tracer)
    run_spans.start()
    cancelled = RunCancelled(
        "The agent run was cancelled.",
        usage=RunUsage(input_tokens=11, output_tokens=0),
    )

    run_spans.record_run_result(cancelled)
    run_spans.finish()

    spans = {span.name: span for span in exporter.get_finished_spans()}
    inference_attrs = dict(spans["llm.inference"].attributes or {})
    assert inference_attrs["llm.usage.input_tokens"] == 11
    assert inference_attrs["llm.usage.output_tokens"] == 0
    assert "response.output" not in dict(spans["agui.execute"].attributes or {})


@pytest.mark.asyncio
async def test_client_disconnect_records_usage_before_spans_end(
    mocker: MockerFixture, otel: tuple[Any, InMemorySpanExporter]
) -> None:
    """A client disconnect records the run on the spans while they are open.

    The cancellation recorder runs inside the tracing wrapper, so the run's
    usage is set on ``llm.inference`` before ``trace_stream`` ends the spans.
    With the wrappers the other way round, the spans would already be ended
    and OpenTelemetry would drop the attributes.
    """
    tracer, exporter = otel
    mocker.patch("agui.run_tracing.tracer", tracer)
    record_usage = mocker.patch("agui.run_stream.record_run_token_usage")
    mocker.patch("agui.run_stream.record_run_persistence")
    # The partial response makes ``RunCancelled.response`` available, so the
    # only thing deciding whether the attributes land is the wrapper order.
    cancelled = RunCancelled(
        "The agent run was cancelled.",
        messages=[ModelResponse(parts=[TextPart(content="partial answer")])],
        usage=RunUsage(input_tokens=11, output_tokens=3),
    )
    mocker.patch.object(RunCancelled, "from_cancellation", return_value=cancelled)

    async def disconnected_stream(**_kwargs: Any) -> AsyncIterator[BaseEvent]:
        """Yield one event, then fail as a client disconnect does."""
        yield RunStartedEvent(thread_id=THREAD_ID, run_id=RUN_ID)
        raise asyncio.CancelledError()

    adapter = mocker.Mock()
    adapter.run_stream.side_effect = disconnected_stream
    stream = run_agui_stream(
        adapter,
        user_id=USER_ID,
        provider_id=PROVIDER_ID,
        model_id=MODEL_ID,
        resolved_run=None,
        root_span=tracer.start_span("agui.handle_request"),
    )

    with pytest.raises(asyncio.CancelledError):
        async for _ in stream:
            pass

    record_usage.assert_called_once()
    spans = {span.name: span for span in exporter.get_finished_spans()}
    assert set(spans) == {"agui.handle_request", "agui.execute", "llm.inference"}
    inference = spans["llm.inference"]
    inference_attrs = dict(inference.attributes or {})
    assert inference_attrs["llm.usage.input_tokens"] == 11
    assert inference_attrs["llm.usage.output_tokens"] == 3
    assert [e.name for e in inference.events] == [
        "llm.inference.started",
        "llm.inference.completed",
    ]
    execute_attrs = dict(spans["agui.execute"].attributes or {})
    assert execute_attrs["response.output"] == "partial answer"
