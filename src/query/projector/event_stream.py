"""The streaming-query projector: pydantic-ai run events to today's SSE (LCORE-4724).

``/v1/streaming_query`` has a public SSE contract (``start``, ``token``,
``tool_call``, ``tool_result``, ``turn_complete``, ``compaction``,
``interrupted``, ``error``, ``end``; see ``docs/devel_doc/query_endpoint.md``).
On the pydantic-ai agent path the run produces native events; this module
projects them onto that contract through pydantic-ai's ``UIEventStream``,
one hook per event kind, and replaces the ``dispatch_stream_event`` chain of
``utils.agents.streaming`` once the endpoint switches over (LCORE-4728).

The projector owns the projection and nothing else: it does not build or run
the agent, persist, or touch quota. Wire names and payload models
(``models.common.agents.stream_payloads``) are unchanged. The ``end`` event
needs the persisted turn and the quota balances, so it stays with the
endpoint, which reads this stream's accumulator and run result after the
stream.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Final

from ogx_client import ApiException
from pydantic_ai import AgentRunError, AgentRunResultEvent
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import (
    CapabilityEvent,
    FunctionToolResultEvent,
    TextPart,
    TextPartDelta,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.ui import NativeEvent, OnCancelFunc, OnCompleteFunc, UIEventStream

from constants import MEDIA_TYPE_JSON
from log import get_logger
from models.api.responses.error import (
    AbstractErrorResponse,
    InternalServerErrorResponse,
)
from models.common.agents import (
    AgentRunDeps,
    AgentTurnAccumulator,
    CompactionStreamPayload,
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
from utils.agents.tool_processor import (
    process_function_tool_call,
    process_function_tool_result,
)
from utils.stream_interrupts import build_interrupted_response
from utils.tiered_compaction import CompactionStartedEvent

logger = get_logger(__name__)

DEFAULT_REFUSAL_RESPONSE: Final[str] = (
    "I'm sorry, I cannot respond to that request as it violates content policies."
)
"""Text of ``turn_complete`` when the model refused and gave no refusal text."""


def _fresh_accumulator() -> AgentTurnAccumulator:
    """Return an accumulator for a turn with no RAG configuration."""
    return AgentTurnAccumulator(
        vector_store_ids=[], rag_id_mapping={}, turn_summary=TurnSummary()
    )


@dataclass
class StreamingQueryEventStream(
    UIEventStream[None, StreamEventPayload, AgentRunDeps, str]
):
    """Project a streaming-query agent run onto the endpoint's SSE payloads.

    Attributes:
        conversation_id: Conversation the turn belongs to; on the ``start`` event.
        request_id: Request identifier; on the ``start`` event.
        media_type: Media type the client accepts; JSON payloads or plain text.
        model_id: The ``provider/model`` of the run, named in error payloads.
        state: The per-turn accumulator, shared with the endpoint, which reads
            the turn summary and the run result from it after the stream.

    """

    conversation_id: str = ""
    request_id: str = ""
    media_type: str = MEDIA_TYPE_JSON
    model_id: str = ""
    state: AgentTurnAccumulator = field(default_factory=_fresh_accumulator)
    _run_failed: bool = field(default=False, init=False, repr=False)

    async def transform_stream(
        self,
        stream: AsyncIterator[NativeEvent],
        on_complete: OnCompleteFunc[StreamEventPayload] | None = None,
        on_cancel: OnCancelFunc[StreamEventPayload] | None = None,
    ) -> AsyncIterator[StreamEventPayload]:
        """Project the run's events, noting when the run itself failed.

        pydantic-ai closes the tool calls still pending when a run fails with
        synthetic ``failed`` returns before ``on_error``. The note lets
        ``handle_function_tool_result`` tell those from a failed return a tool
        produced.
        """
        async for event in super().transform_stream(
            self._noting_failure(stream), on_complete, on_cancel
        ):
            yield event

    async def _noting_failure(
        self, stream: AsyncIterator[NativeEvent]
    ) -> AsyncIterator[NativeEvent]:
        """Pass the run's events through; remember if the run raised."""
        try:
            async for event in stream:
                yield event
        except RunCancelled:
            raise
        except Exception:
            self._run_failed = True
            raise

    def encode_event(self, event: StreamEventPayload) -> str:
        """Serialize a payload as an SSE ``data:`` line or as plain text."""
        if self.media_type == MEDIA_TYPE_JSON:
            return event.serialize_json()
        return event.serialize_text()

    async def before_stream(self) -> AsyncIterator[StreamEventPayload]:
        """Open the stream with the ``start`` event."""
        yield StartStreamPayload.create(
            conversation_id=self.conversation_id, request_id=self.request_id
        )

    def _token(self, text: str) -> TokenStreamPayload:
        """Record a text chunk on the turn and build its ``token`` payload."""
        self.state.text_parts.append(text)
        self.state.turn_summary.partial_tokens.append(text)
        payload = TokenStreamPayload.create(chunk_id=self.state.chunk_id, token=text)
        self.state.chunk_id += 1
        self.state.turn_summary.next_chunk_id = self.state.chunk_id
        return payload

    async def handle_text_start(
        self, part: TextPart, follows_text: bool = False
    ) -> AsyncIterator[StreamEventPayload]:
        """Emit the first chunk of a text part as a ``token`` event."""
        self.state.increment_round_if_pending()
        yield self._token(part.content)

    async def handle_text_delta(
        self, delta: TextPartDelta
    ) -> AsyncIterator[StreamEventPayload]:
        """Emit a text delta as a ``token`` event."""
        yield self._token(delta.content_delta)

    async def handle_text_end(
        self, part: TextPart, followed_by_text: bool = False
    ) -> AsyncIterator[StreamEventPayload]:
        """Close a text part: fold it into the turn's response text."""
        self.state.turn_summary.llm_response += (
            part.content or "".join(self.state.text_parts) + "\n\n"
        )
        self.state.text_parts.clear()
        return
        yield  # pragma: no cover

    async def handle_run_result(
        self, event: AgentRunResultEvent
    ) -> AsyncIterator[StreamEventPayload]:
        """Close the turn with ``turn_complete`` carrying the final text."""
        self.state.run_result = event.result
        response = event.result.response
        self.state.turn_summary.id = response.provider_response_id or ""
        if response.finish_reason == "content_filter":
            provider_details: dict[str, Any] = response.provider_details or {}
            final_text = (
                provider_details.get("refusal_response") or DEFAULT_REFUSAL_RESPONSE
            )
        else:
            final_text = response.text or "".join(self.state.text_parts)
        payload = TurnCompleteStreamPayload.create(
            chunk_id=self.state.chunk_id, token=final_text
        )
        self.state.chunk_id += 1
        self.state.turn_summary.next_chunk_id = self.state.chunk_id
        yield payload

    async def handle_tool_call_end(
        self, part: ToolCallPart
    ) -> AsyncIterator[StreamEventPayload]:
        """Emit a ``tool_call`` when the model's tool-call part is complete.

        Every tool of the agent is a function tool: MCP servers and file search
        run inside the agent loop as function tools (migration design
        ``docs/design/inference-backend-migration/pai-tools-mcp-filesearch-summary.md``),
        so their calls arrive as ``ToolCallPart``, not as native tool parts. The
        base class's native-tool hooks are left alone and emit nothing.
        """
        if summary := process_function_tool_call(self.state, part):
            yield ToolCallStreamPayload(data=summary)

    async def handle_function_tool_result(
        self, event: FunctionToolResultEvent
    ) -> AsyncIterator[StreamEventPayload]:
        """Emit a ``tool_result`` for a tool's return (``ToolReturnPart``)."""
        part = event.part
        if not isinstance(part, ToolReturnPart):
            return
        if part.outcome == "interrupted" or (
            part.outcome == "failed" and self._run_failed
        ):
            # pydantic-ai closes a dispatched call the run did not finish with a
            # synthetic return before the interrupted or error event; the
            # client gets that event, not a tool_result the tool never produced.
            # A failed return the tool itself produced, while the run went on,
            # is reported like any other.
            return
        if result := process_function_tool_result(self.state, part):
            yield ToolResultStreamPayload(data=result)

    async def handle_capability_event(
        self, event: CapabilityEvent
    ) -> AsyncIterator[StreamEventPayload]:
        """Emit ``compaction`` when the compaction capability starts (LCORE-4693).

        The base class drops capability events; this is the one the endpoint
        exposes.
        """
        if isinstance(event, CompactionStartedEvent):
            logger.debug(
                "Compaction started: %d messages toward %d tokens",
                event.message_count,
                event.target_tokens,
            )
            yield CompactionStreamPayload.create(conversation_id=self.conversation_id)

    async def on_error(self, error: Exception) -> AsyncIterator[StreamEventPayload]:
        """Close the stream with the ``error`` event for a failed run.

        Agent and inference failures map as they do today; anything else is
        the generic internal error, its detail in the log.
        """
        yield ErrorStreamPayload.from_error_response(self._error_response(error))

    def _error_response(self, error: Exception) -> AbstractErrorResponse:
        """Map a run failure to the error body the query endpoints report."""
        if isinstance(error, (AgentRunError, ApiException, RuntimeError)):
            return map_agent_inference_error(error, self.model_id)
        logger.error("Query run failed: %s", error, exc_info=error)
        return InternalServerErrorResponse.generic()

    async def on_cancelled(
        self, cancelled: RunCancelled
    ) -> AsyncIterator[StreamEventPayload]:
        """Close an interrupted run: the interruption suffix, then ``interrupted``.

        The run was cancelled through its token (LCORE-4731). The text so far
        is kept on the turn as the interrupted response; persisting it and
        charging the usage in ``cancelled.usage`` stay with the endpoint.
        """
        full_text, suffix = build_interrupted_response(
            self.state.turn_summary.partial_tokens
        )
        self.state.turn_summary.llm_response = full_text
        payload = TokenStreamPayload.create(chunk_id=self.state.chunk_id, token=suffix)
        self.state.chunk_id += 1
        self.state.turn_summary.next_chunk_id = self.state.chunk_id
        yield payload
        yield InterruptedStreamPayload.create(request_id=self.request_id)
