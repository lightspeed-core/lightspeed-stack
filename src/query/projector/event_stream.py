"""Project agent run events into the query streaming and synchronous wire formats."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from ogx_client import ApiException
from pydantic_ai import AgentRunError, AgentRunResultEvent
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import (
    CapabilityEvent,
    FunctionToolResultEvent,
    ModelResponse,
    TextPart,
    TextPartDelta,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.ui import NativeEvent, OnCancelFunc, OnCompleteFunc, UIEventStream

from agent.execution.projector import AgentEventProjector
from agent.execution.turn_summary import record_tool_call, record_tool_result
from constants import DEFAULT_REFUSAL_RESPONSE, MEDIA_TYPE_JSON
from log import get_logger
from models.api.responses.error import (
    AbstractErrorResponse,
    InternalServerErrorResponse,
)
from models.common.agents import (
    AgentRunDeps,
    AgentTurnAccumulator,
    CompactionStreamPayload,
    EndStreamPayload,
    ErrorStreamPayload,
    InterruptedStreamPayload,
    StartStreamPayload,
    StreamEventPayload,
    TokenStreamPayload,
    ToolCallStreamPayload,
    ToolResultStreamPayload,
    TurnCompleteStreamPayload,
)
from models.common.turn_summary import TurnSummary
from utils.agents.error_handler import map_agent_inference_error
from utils.agents.query import (
    AgentFinishReason,
    extract_agent_token_usage,
    get_agent_finish_reason,
    get_finish_reason_error,
)
from utils.referenced_documents import deduplicate_referenced_documents
from utils.stream_interrupts import build_interrupted_response
from utils.tiered_compaction import CompactionStartedEvent

logger = get_logger(__name__)


def _http_exception_from_error_payload(payload: ErrorStreamPayload) -> HTTPException:
    """Map a projected error event to the HTTP failure buffered /query expects."""
    data = payload.data
    return HTTPException(
        status_code=data.status_code,
        detail={"response": data.response, "cause": data.cause},
    )


@dataclass(kw_only=True)
class QueryEventStream(  # pylint: disable=too-many-instance-attributes
    UIEventStream[None, StreamEventPayload, AgentRunDeps, str],
    AgentEventProjector[StreamEventPayload],
):
    """Project one agent run into query stream events or a turn summary.

    Use transform_stream for SSE encoding; use consume for the synchronous
    query body. Errors and cancellations become error or interrupted events on
    the wire.

    Attributes:
        request_id: Request id included on the start event.
        media_type: Client format for encoded events (JSON or plain text).
        model_id: provider/model label used in error payloads.
        endpoint_path: Metrics path when recording token usage.
        run_deps: Per-run metadata for the end event (including in-run compaction).
        available_quotas: Remaining quotas; observe updates before the end event.
        state: Accumulator for tools, text, and the wire turn summary.
            Its conversation_id, when set, is used on start and compaction events.

    """

    request_id: str
    media_type: str
    model_id: str
    endpoint_path: str
    run_deps: AgentRunDeps
    available_quotas: dict[str, int]
    state: AgentTurnAccumulator
    _run_failed: bool = field(default=False, init=False, repr=False)

    @property
    def summary(self) -> TurnSummary:
        """Mutable turn summary built while projecting events."""
        return self.state.turn_summary

    async def transform_stream(
        self,
        stream: AsyncIterator[NativeEvent],
        on_complete: OnCompleteFunc[StreamEventPayload] | None = None,
        on_cancel: OnCancelFunc[StreamEventPayload] | None = None,
    ) -> AsyncIterator[StreamEventPayload]:
        """Project native events and remember whether the run failed."""
        async for event in super().transform_stream(
            self._track_native_run_error(stream), on_complete, on_cancel
        ):
            yield event

    async def _track_native_run_error(
        self, stream: AsyncIterator[NativeEvent]
    ) -> AsyncIterator[NativeEvent]:
        """Pass native events through; mark run failure except on cancellation."""
        try:
            async for event in stream:
                yield event
        except Exception as error:
            self._run_failed = not isinstance(error, RunCancelled)
            raise error

    def encode_event(self, event: StreamEventPayload) -> str:
        """Serialize one payload as JSON SSE or plain text."""
        if self.media_type == MEDIA_TYPE_JSON:
            return event.serialize_json()
        return event.serialize_text()

    async def consume(self, stream: AsyncIterator[NativeEvent]) -> TurnSummary:
        """Drain the stream and return the accumulated turn summary.

        Args:
            stream: Native agent run events.

        Returns:
            Turn summary built during projection.

        Raises:
            HTTPException: When projection emits an error payload (buffered /query).

        """
        async for payload in self.transform_stream(stream):
            if isinstance(payload, ErrorStreamPayload):
                raise _http_exception_from_error_payload(payload)
        return self.summary

    async def before_stream(self) -> AsyncIterator[StreamEventPayload]:
        """Emit the opening start event."""
        yield StartStreamPayload.create(
            conversation_id=self.state.conversation_id or "",
            request_id=self.request_id,
        )

    def _token(self, text: str) -> TokenStreamPayload:
        """Append text to the turn and build a token payload."""
        self.state.text_parts.append(text)
        self.summary.partial_tokens.append(text)
        payload = TokenStreamPayload.create(chunk_id=self.state.chunk_id, token=text)
        self.state.chunk_id += 1
        self.summary.next_chunk_id = self.state.chunk_id
        return payload

    async def handle_text_start(
        self, part: TextPart, follows_text: bool = False
    ) -> AsyncIterator[StreamEventPayload]:
        """Emit the first chunk of a model text part."""
        self.state.increment_round_if_pending()
        yield self._token(part.content)

    async def handle_text_delta(
        self, delta: TextPartDelta
    ) -> AsyncIterator[StreamEventPayload]:
        """Emit a streaming text delta."""
        yield self._token(delta.content_delta)

    async def handle_text_end(
        self, part: TextPart, followed_by_text: bool = False
    ) -> AsyncIterator[StreamEventPayload]:
        """Flush buffered text into the turn summary."""
        self.state.turn_summary.llm_response += (
            part.content or "".join(self.state.text_parts) + "\n\n"
        )
        self.state.text_parts.clear()
        return
        yield  # pragma: no cover

    async def handle_run_result(
        self, event: AgentRunResultEvent
    ) -> AsyncIterator[StreamEventPayload]:
        """Emit turn_complete, then error or end depending on finish reason.

        The end event includes citations recorded on the run dependencies.
        """
        self.state.run_result = event.result
        response = event.result.response
        final_text = self._resolved_llm_text(response)
        self.summary.llm_response = self.summary.llm_response or final_text
        payload = TurnCompleteStreamPayload.create(
            chunk_id=self.state.chunk_id,
            token=final_text,
        )
        self.state.chunk_id += 1
        self.summary.next_chunk_id = self.state.chunk_id
        yield payload
        finish_reason = get_agent_finish_reason(response)
        if finish_reason != AgentFinishReason.SUCCESS:
            yield ErrorStreamPayload.from_error_response(
                get_finish_reason_error(finish_reason, self.model_id)
            )
            return
        self.state.turn_summary.token_usage = extract_agent_token_usage(
            event.result.usage,
            self.model_id,
            self.endpoint_path,
        )
        self.state.turn_summary.referenced_documents = deduplicate_referenced_documents(
            [
                *self.run_deps.referenced_documents,
                *self.state.turn_summary.referenced_documents,
            ]
        )
        yield EndStreamPayload.create(
            referenced_documents=self.state.turn_summary.referenced_documents,
            context_status=self.run_deps.context_status,
            input_tokens=self.state.turn_summary.token_usage.input_tokens,
            output_tokens=self.state.turn_summary.token_usage.output_tokens,
            available_quotas=self.available_quotas,
        )

    def _resolved_llm_text(self, response: ModelResponse) -> str:
        """Resolve assistant text for turn_complete, including policy refusals.

        Args:
            response: Final model response from the agent run.

        Returns:
            Text to expose on turn_complete and in the turn summary.

        """
        if response.finish_reason == "content_filter":
            provider_details: dict[str, Any] = response.provider_details or {}
            return provider_details.get("refusal_response") or DEFAULT_REFUSAL_RESPONSE
        return response.text or "".join(self.state.text_parts)

    async def handle_tool_call_end(
        self, part: ToolCallPart
    ) -> AsyncIterator[StreamEventPayload]:
        """Emit a tool_call event when a tool invocation is complete."""
        if summary := record_tool_call(self.state, part):
            yield ToolCallStreamPayload(data=summary)

    async def handle_function_tool_result(
        self, event: FunctionToolResultEvent
    ) -> AsyncIterator[StreamEventPayload]:
        """Emit a tool_result event for a successful function tool return."""
        part = event.part
        if not isinstance(part, ToolReturnPart):
            return
        if part.outcome == "interrupted" or (
            part.outcome == "failed" and self._run_failed
        ):
            return
        if result := record_tool_result(self.state, part):
            yield ToolResultStreamPayload(data=result)

    async def handle_capability_event(
        self, event: CapabilityEvent
    ) -> AsyncIterator[StreamEventPayload]:
        """Emit compaction when in-run history compaction starts."""
        if isinstance(event, CompactionStartedEvent):
            logger.debug(
                "Compaction started: %d messages toward %d tokens",
                event.message_count,
                event.target_tokens,
            )
            yield CompactionStreamPayload.create(
                conversation_id=self.state.conversation_id or ""
            )

    async def on_error(self, error: Exception) -> AsyncIterator[StreamEventPayload]:
        """Emit an error event for a failed run."""
        yield ErrorStreamPayload.from_error_response(self._error_response(error))

    def _error_response(self, error: Exception) -> AbstractErrorResponse:
        """Map an exception to the structured error body for the wire.

        Args:
            error: Failure raised during the agent run.

        Returns:
            OpenAPI-aligned error model for ErrorStreamPayload.

        """
        if isinstance(error, (AgentRunError, ApiException, RuntimeError)):
            return map_agent_inference_error(error, self.model_id)
        logger.error("Query run failed: %s", error, exc_info=error)
        return InternalServerErrorResponse.generic()

    async def on_cancelled(
        self, cancelled: RunCancelled
    ) -> AsyncIterator[StreamEventPayload]:
        """Emit the interrupt suffix token and an interrupted event."""
        summary = self.summary
        full_text, suffix = build_interrupted_response(summary.partial_tokens)
        summary.llm_response = full_text
        payload = TokenStreamPayload.create(chunk_id=self.state.chunk_id, token=suffix)
        self.state.chunk_id += 1
        summary.next_chunk_id = self.state.chunk_id
        yield payload
        yield InterruptedStreamPayload.create(request_id=self.request_id)
