"""OpenTelemetry spans for AG-UI agent runs.

The ``/agui`` endpoint returns a streaming response, so its spans outlive the
request handler. The handler starts the ``agui.handle_request`` root span and
hands it to ``AGUIRunSpans``, which opens ``agui.execute`` and its
``llm.inference`` child when the stream starts and ends all three spans when
the stream finishes. Spans are parented explicitly rather than made current,
because the stream is consumed outside the handler's context.
"""

from collections.abc import AsyncIterable, AsyncIterator
from typing import Any, Optional

from ag_ui.core import (
    BaseEvent,
    RunErrorEvent,
    TextPart,
    ToolCallStartEvent,
    UserMessage,
)
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from pydantic_ai import AgentRunResult

from log import get_logger
from models.api.requests.agui import AGUIRunAgentInput
from utils.otel_tracing import (
    SpanAttributes,
    SpanEvents,
    add_span_event,
    anonymize_value,
    set_span_attributes,
)

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)


async def _aclose_if_supported(stream: AsyncIterable[Any]) -> None:
    """Close an async iterable when it exposes ``aclose``.

    ``adapter.run_stream`` is annotated as ``AsyncIterator`` but returns an
    async generator, so ``aclose`` is looked up rather than assumed.

    Parameters:
        stream: The stream to close, if it supports closing.

    """
    aclose = getattr(stream, "aclose", None)
    if aclose is not None:
        await aclose()


def extract_latest_user_input(run_input: AGUIRunAgentInput) -> str:
    """Return the text of the most recent user message in the run input.

    Non-text content parts (images, audio, documents) are skipped.

    Parameters:
        run_input: The AG-UI run input sent by the client.

    Returns:
        The latest user message text, or an empty string if there is none.

    """
    for message in reversed(run_input.messages):
        if not isinstance(message, UserMessage):
            continue
        if isinstance(message.content, str):
            return message.content
        return "".join(
            part.text for part in message.content if isinstance(part, TextPart)
        )
    return ""


def root_span_attributes(
    user_id: str, run_input: AGUIRunAgentInput
) -> dict[SpanAttributes, Any]:
    """Build the initial ``agui.handle_request`` root span attributes.

    Parameters:
        user_id: Authenticated user id; anonymized before it is recorded.
        run_input: The AG-UI run input sent by the client.

    Returns:
        Span attribute mapping ready for ``set_span_attributes``.

    """
    return {
        SpanAttributes.USER_ID: anonymize_value(user_id) if user_id else "",
        SpanAttributes.INPUT: extract_latest_user_input(run_input),
        SpanAttributes.SESSION_ID: run_input.thread_id,
    }


class AGUIRunSpans:
    """Own the ``agui.execute`` and ``llm.inference`` spans of one AG-UI run.

    Attributes:
        root_span: The ``agui.handle_request`` span, ended with the stream.
        provider_id: Resolved provider id recorded on ``llm.inference``.
        model_id: Resolved model id recorded on ``llm.inference``.

    """

    def __init__(self, root_span: trace.Span, provider_id: str, model_id: str):
        """Store the root span and model ids; spans start with the stream.

        Parameters:
            root_span: The ``agui.handle_request`` span for this request.
            provider_id: Resolved provider id.
            model_id: Resolved model id.

        """
        self.root_span = root_span
        self.provider_id = provider_id
        self.model_id = model_id
        self._execute_span: Optional[trace.Span] = None
        self._inference_span: Optional[trace.Span] = None
        self._tool_call_names: list[str] = []

    def start(self) -> None:
        """Start ``agui.execute`` under the root and ``llm.inference`` under it."""
        self._execute_span = tracer.start_span(
            "agui.execute", context=trace.set_span_in_context(self.root_span)
        )
        self._inference_span = tracer.start_span(
            "llm.inference", context=trace.set_span_in_context(self._execute_span)
        )
        set_span_attributes(
            self._inference_span,
            {
                SpanAttributes.LLM_MODEL_ID: self.model_id,
                SpanAttributes.LLM_PROVIDER_ID: self.provider_id,
            },
        )
        add_span_event(self._inference_span, SpanEvents.LLM_INFERENCE_STARTED)

    def observe_event(self, event: BaseEvent) -> None:
        """Collect tool call names and mark the spans failed on a run error.

        Parameters:
            event: An AG-UI event emitted by the run.

        """
        if isinstance(event, ToolCallStartEvent):
            self._tool_call_names.append(event.tool_call_name)
        elif isinstance(event, RunErrorEvent):
            for span in (self._inference_span, self._execute_span, self.root_span):
                if span is not None:
                    span.set_status(Status(StatusCode.ERROR, event.message))

    def record_run_result(self, run_result: AgentRunResult[Any]) -> None:
        """Record token usage on ``llm.inference`` and output on ``agui.execute``.

        Parameters:
            run_result: The completed agent run.

        """
        if self._inference_span is not None:
            set_span_attributes(
                self._inference_span,
                {
                    SpanAttributes.LLM_USAGE_INPUT_TOKENS: run_result.usage.input_tokens,
                    SpanAttributes.LLM_USAGE_OUTPUT_TOKENS: (
                        run_result.usage.output_tokens
                    ),
                },
            )
            add_span_event(self._inference_span, SpanEvents.LLM_INFERENCE_COMPLETED)
        output_text = run_result.response.text
        if self._execute_span is not None and output_text:
            self._execute_span.set_attribute(SpanAttributes.OUTPUT, output_text)

    def finish(self) -> None:
        """Record tool call attributes and end all spans, innermost first."""
        if self._execute_span is not None and self._tool_call_names:
            set_span_attributes(
                self._execute_span,
                {
                    SpanAttributes.TOOL_CALLS_COUNT: len(self._tool_call_names),
                    SpanAttributes.TOOL_CALLS_NAMES: ",".join(
                        sorted(set(self._tool_call_names))
                    ),
                },
            )
            add_span_event(self._execute_span, SpanEvents.TOOL_EXECUTION_COMPLETED)
        for span in (self._inference_span, self._execute_span, self.root_span):
            if span is not None:
                span.end()

    async def trace_stream(
        self, events: AsyncIterator[BaseEvent]
    ) -> AsyncIterator[BaseEvent]:
        """Wrap the run's event stream so the spans cover its whole lifetime.

        Parameters:
            events: The AG-UI event stream produced by the adapter.

        Yields:
            The events of ``events``, unchanged.

        """
        self.start()
        try:
            async for event in events:
                self.observe_event(event)
                yield event
        finally:
            try:
                # On an early close (e.g. client disconnect) this cascades
                # down to pydantic-ai's ``async with`` and releases the run.
                await _aclose_if_supported(events)
            except Exception:  # pylint: disable=broad-exception-caught
                # Runs after the response is gone, so nobody can act on it.
                logger.exception("Failed to close the AG-UI run stream")
            finally:
                self.finish()
