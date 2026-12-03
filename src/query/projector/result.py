"""The query result projector: a pydantic-ai agent run to the ``/v1/query`` turn (LCORE-4725).

``/v1/query`` answers with one JSON body built from the completed turn: the
answer text, tool calls and results, RAG chunks, referenced documents and
token usage. On the pydantic-ai agent path the run produces the same native
events the streaming endpoint projects; this projector consumes that stream
through :class:`StreamingQueryEventStream`, discards the SSE payloads, and
hands the endpoint the accumulated turn summary. Streaming and non-streaming
query therefore cannot drift: one accumulation, two outputs.

A run that did not succeed is an HTTP error here, as on today's query path:
a refusal or a length stop maps through ``get_finish_reason_error``, an
agent or inference failure through ``map_agent_inference_error``, and a
cancelled run is the cancelled error. The endpoint keeps the conversation
id, quota and persistence, as today.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from pydantic_ai.exceptions import RunCancelled

from log import get_logger
from models.api.responses.error import InternalServerErrorResponse
from models.common.agents import StreamEventPayload
from models.common.turn_summary import TurnSummary
from query.projector.event_stream import StreamingQueryEventStream
from utils.agents.query import (
    AgentFinishReason,
    extract_agent_token_usage,
    get_agent_finish_reason,
    get_finish_reason_error,
)

logger = get_logger(__name__)


@dataclass
class QueryResultProjector(StreamingQueryEventStream):
    """Accumulate a query run from its native events into a turn summary.

    The same hooks as the streaming projector fill the accumulator; the
    payloads they yield are dropped. Errors are kept instead of being
    projected, so :meth:`project` can raise them the way ``/v1/query`` does.

    Attributes:
        endpoint_path: Endpoint label for the token usage metrics.
        error: The exception that ended the run, when one did.

    """

    endpoint_path: str = ""
    error: Exception | None = field(default=None, repr=False)

    async def on_error(self, error: Exception) -> AsyncIterator[StreamEventPayload]:
        """Keep the error for :meth:`project`; the query endpoint raises, not streams."""
        self.error = error
        return
        yield  # pragma: no cover

    async def on_cancelled(
        self, cancelled: RunCancelled
    ) -> AsyncIterator[StreamEventPayload]:
        """Keep the cancellation for :meth:`project`."""
        self.error = cancelled
        return
        yield  # pragma: no cover

    async def project(self, stream: AsyncIterator[Any]) -> TurnSummary:
        """Consume the run's native events and return the completed turn.

        Parameters:
            stream: The native events of ``agent.run_stream_events``.

        Returns:
            The turn summary: answer text, tools, RAG metadata, token usage.

        Raises:
            HTTPException: When the run failed, was cancelled, or ended with a
                finish reason other than success, mapped as the query path
                maps them today.

        """
        async for _ in self.transform_stream(stream):
            pass
        if isinstance(self.error, RunCancelled):
            error_response = get_finish_reason_error(
                AgentFinishReason.CANCELLED, self.model_id
            )
            raise HTTPException(**error_response.model_dump()) from self.error
        if self.error is not None:
            raise HTTPException(
                **self._error_response(self.error).model_dump()
            ) from self.error
        run_result = self.state.run_result
        if run_result is None:
            logger.error("No final result received from agent run")
            raise HTTPException(**InternalServerErrorResponse.generic().model_dump())
        finish_reason = get_agent_finish_reason(run_result.response)
        if finish_reason != AgentFinishReason.SUCCESS:
            error_response = get_finish_reason_error(finish_reason, self.model_id)
            raise HTTPException(**error_response.model_dump())
        self.state.turn_summary.token_usage = extract_agent_token_usage(
            run_result.usage, self.model_id, self.endpoint_path
        )
        return self.state.turn_summary
