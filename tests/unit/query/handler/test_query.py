"""Tests for non-streaming query handler execution."""

from types import SimpleNamespace

import pytest
from pytest_mock import MockerFixture

from agent.execution.accumulator import TurnAccumulator
from query.handler.outcome import on_run_error, on_run_success
from query.handler.query import non_streaming_response, start_query_run
from tests.unit.query.handler.helpers import make_prepared


@pytest.mark.asyncio
async def test_start_query_run_builds_result_projector(mocker: MockerFixture) -> None:
    """start_query_run creates the agent run with QueryEventStream."""
    prepared = make_prepared()
    accumulator = TurnAccumulator.from_prepared(prepared)
    expected = object()
    projector = object()
    mocker.patch(
        "query.handler.common.configuration",
        SimpleNamespace(rag_id_mapping={}),
    )
    mocker.patch(
        "query.handler.query.QueryEventStream",
        return_value=projector,
    )
    create = mocker.patch(
        "query.handler.query.create_agent_run",
        new=mocker.AsyncMock(return_value=expected),
    )

    result = await start_query_run(prepared, accumulator)

    assert result is expected
    create.assert_awaited_once_with(prepared, projector, accumulator)
    assert prepared.cancellation_token is None


@pytest.mark.asyncio
async def test_non_streaming_returns_run_agent_result(
    mocker: MockerFixture,
) -> None:
    """Non-streaming query runs go through the shared agent runner."""
    prepared = make_prepared()
    expected = object()
    run_agent = mocker.patch(
        "query.handler.query.run_agent",
        new=mocker.AsyncMock(return_value=expected),
    )

    assert await non_streaming_response(prepared) is expected
    run_agent.assert_awaited_once()
    assert run_agent.call_args.args[0] is prepared
    assert run_agent.call_args.kwargs["start"] is start_query_run
    assert run_agent.call_args.kwargs["on_success"] is on_run_success
    assert run_agent.call_args.kwargs["on_error"] is on_run_error
