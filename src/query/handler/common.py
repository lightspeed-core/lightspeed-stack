"""Shared agent-run helpers for query and streaming_query handlers."""

from __future__ import annotations

from collections.abc import AsyncIterator

from pydantic_ai.ui import NativeEvent

from agent.execution.prepared import AgentStreamKwargs
from agent.execution.stream import iter_native_agent_events
from agent.execution.turn_summary import enabled_knowledge_source_ids
from configuration import configuration
from models.common.agents import AgentTurnAccumulator
from models.common.turn_summary import TurnSummary
from query.handler.types import PreparedQueryRun, QueryAgentRun


def stream_kwargs(prepared: PreparedQueryRun, run: QueryAgentRun) -> AgentStreamKwargs:
    """Build keyword arguments for the agent event stream call.

    Returns:
        History, run ids, deps, and usage limits for run_stream_events.

    """
    return {
        "message_history": prepared.resolved.message_history,
        "conversation_id": prepared.resolved.conversation_id,
        "run_id": prepared.resolved.run_id,
        "deps": run.accumulator.deps,
        "usage_limits": prepared.settings.model_settings.to_usage_limits(),
        "cancellation_token": prepared.cancellation_token,
    }


def projector_state(prepared: PreparedQueryRun) -> AgentTurnAccumulator:
    """Build wire reducer state with its own turn summary for SSE / consume."""
    conversation_id = prepared.client_conversation_id or None
    return AgentTurnAccumulator(
        vector_store_ids=enabled_knowledge_source_ids(prepared.settings),
        rag_id_mapping=configuration.rag_id_mapping,
        turn_summary=TurnSummary(),
        conversation_id=conversation_id,
    )


def native_events(
    prepared: PreparedQueryRun, run: QueryAgentRun
) -> AsyncIterator[NativeEvent]:
    """Produce native pydantic-ai events for the in-flight query run."""
    return iter_native_agent_events(
        prepared,
        run,
        prepared.prompt,
        stream_kwargs(prepared, run),
    )
