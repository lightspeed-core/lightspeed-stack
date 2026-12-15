"""``/v1/query`` agent run: non-streaming execution."""

from agent.execution.accumulator import TurnAccumulator
from agent.execution.execute import run_agent
from agent.execution.lifecycle import create_agent_run
from agent.execution.observe import observe_turn
from models.api.responses.successful import QueryResponse
from query.handler.common import native_events
from query.handler.common import projector_state as _projector_state
from query.handler.finalize import finalize_run
from query.handler.outcome import on_run_error, on_run_success
from query.handler.types import PreparedQueryRun, QueryAgentRun
from query.projector import QueryEventStream


async def start_query_run(
    prepared: PreparedQueryRun, accumulator: TurnAccumulator
) -> QueryAgentRun:
    """Create the agent, result projector, and inference span."""
    projector = QueryEventStream(
        request_id=prepared.request_id,
        model_id=prepared.settings.model_id,
        media_type=prepared.media_type,
        state=_projector_state(prepared),
        run_deps=accumulator.deps,
        endpoint_path=prepared.endpoint_path,
        available_quotas=prepared.available_quotas,
    )
    return await create_agent_run(prepared, projector, accumulator)


async def non_streaming_response(prepared: PreparedQueryRun) -> QueryResponse:
    """Run the agent and return the completed query body.

    Returns:
        Completed ``QueryResponse`` after persistence and quota updates.

    """
    return await run_agent(
        prepared,
        start=start_query_run,
        native_events=native_events,
        observe=observe_turn,
        finalize=finalize_run,
        on_error=on_run_error,
        on_success=on_run_success,
    )
