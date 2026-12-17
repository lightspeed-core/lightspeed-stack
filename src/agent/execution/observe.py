"""Fill the turn accumulator from native agent events and charge quota."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TypeVar

from pydantic_ai import AgentRunResultEvent
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.ui import NativeEvent

from agent.execution.prepared import AgentRun, PreparedRun
from agent.execution.projector import AgentEventProjector
from agent.execution.quota import consume_run_tokens
from agent.execution.turn_summary import (
    build_turn_summary,
    enabled_knowledge_source_ids,
)
from configuration import configuration

ProjectorT = TypeVar("ProjectorT", bound=AgentEventProjector)


def record_observed_outcome(prepared: PreparedRun, run: AgentRun[ProjectorT]) -> None:
    """Build the turn summary and charge quota from the recorded outcome."""
    accumulator = run.accumulator
    outcome = accumulator.outcome
    if outcome is None:
        return
    summary = build_turn_summary(
        outcome,
        accumulator.deps,
        model_id=prepared.settings.model_id,
        endpoint_path=prepared.endpoint_path,
        vector_store_ids=enabled_knowledge_source_ids(prepared.settings),
        rag_id_mapping=configuration.rag_id_mapping,
    )
    summary.id = prepared.resolved.run_id
    accumulator.turn_summary = summary
    consume_run_tokens(prepared, summary)


async def observe_turn(
    prepared: PreparedRun,
    run: AgentRun[ProjectorT],
    native_events: AsyncIterator[NativeEvent],
) -> AsyncIterator[NativeEvent]:
    """Re-yield native events after recording outcome and charging quota.

    Charges on AgentRunResultEvent before yield. Cancelled runs charge only
    when the outcome is RunCancelled.

    Args:
        prepared: Resolved state for the run.
        run: In-flight agent run whose accumulator is filled.
        native_events: Native run_stream_events iterator.

    Yields:
        The same native events, unchanged.

    Raises:
        RunCancelled: Re-raised after optional quota charge.
        Exception: Recorded on the accumulator, then re-raised.

    """
    accumulator = run.accumulator
    try:
        async for event in native_events:
            if isinstance(event, AgentRunResultEvent):
                record_observed_outcome(prepared, run)
            yield event
    except RunCancelled:
        if isinstance(accumulator.outcome, RunCancelled):
            record_observed_outcome(prepared, run)
        raise
    except Exception as exc:
        accumulator.error = exc
        if accumulator.outcome is None:
            consume_run_tokens(prepared, accumulator.turn_summary)
        raise
