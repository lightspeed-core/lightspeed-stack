"""Tests for shared observe helpers."""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from pydantic_ai import AgentRunResultEvent
from pydantic_ai.exceptions import RunCancelled
from pytest_mock import MockerFixture

from agent.execution.observe import observe_turn
from models.common.turn_summary import TurnSummary
from tests.unit.agent.execution.helpers import (
    make_prepared,
    make_run,
    patch_observe_quota,
    raising_events,
    stream_like_native_events,
)
from utils.token_counter import TokenCounter


@pytest.mark.asyncio
async def test_observe_turn_records_cancelled_run(mocker: MockerFixture) -> None:
    """RunCancelled charges when native stream recorded a cancel outcome."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    built = TurnSummary(
        id="resp_test",
        token_usage=TokenCounter(input_tokens=3, output_tokens=1),
    )
    consume = patch_observe_quota(mocker, built)
    cancelled = RunCancelled("stopped")

    async def _native() -> AsyncIterator[Any]:
        async for event in stream_like_native_events(run, [], error=cancelled):
            yield event

    with pytest.raises(RunCancelled, match="stopped"):
        async for _ in observe_turn(prepared, run, _native()):
            pass

    assert run.accumulator.error is None
    assert isinstance(run.accumulator.outcome, RunCancelled)
    assert run.accumulator.turn_summary is built
    assert run.accumulator.turn_summary.token_usage == built.token_usage
    consume.assert_called_once()


@pytest.mark.asyncio
async def test_observe_turn_charges_before_result_event(mocker: MockerFixture) -> None:
    """Quota is charged before the projector receives AgentRunResultEvent."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    outcome = mocker.MagicMock()
    summary = TurnSummary(token_usage=TokenCounter(input_tokens=2, output_tokens=4))
    consume = patch_observe_quota(mocker, summary)
    charged = False

    def _mark_charged(*_args: object, **_kwargs: object) -> None:
        nonlocal charged
        charged = True

    consume.side_effect = _mark_charged

    async def _native() -> AsyncIterator[Any]:
        async for event in stream_like_native_events(
            run,
            [mocker.MagicMock(), AgentRunResultEvent(result=outcome)],
        ):
            yield event

    seen: list[bool] = []
    async for event in observe_turn(prepared, run, _native()):
        if isinstance(event, AgentRunResultEvent):
            seen.append(charged)
            assert run.accumulator.outcome is outcome

    assert seen == [True]
    consume.assert_called_once()


@pytest.mark.asyncio
async def test_observe_turn_skips_charge_when_outcome_missing_on_result(
    mocker: MockerFixture,
) -> None:
    """observe records only after stream.py sets outcome on the accumulator."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    consume = patch_observe_quota(mocker)
    outcome = mocker.MagicMock()

    async def _native_without_stream() -> AsyncIterator[Any]:
        yield AgentRunResultEvent(result=outcome)

    async for _ in observe_turn(prepared, run, _native_without_stream()):
        pass

    assert run.accumulator.outcome is None
    consume.assert_not_called()


@pytest.mark.asyncio
async def test_observe_turn_marks_failure_on_other_errors(
    mocker: MockerFixture,
) -> None:
    """Non-cancel exceptions record accumulator.error and charge snapped usage."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    run.accumulator.turn_summary.token_usage = TokenCounter(
        input_tokens=7, output_tokens=2
    )
    consume = patch_observe_quota(mocker)

    with pytest.raises(RuntimeError, match="model failed"):
        async for _ in observe_turn(
            prepared, run, raising_events(RuntimeError("model failed"))
        ):
            pass

    assert run.accumulator.outcome is None
    assert isinstance(run.accumulator.error, RuntimeError)
    consume.assert_called_once()


@pytest.mark.asyncio
async def test_observe_turn_skips_quota_when_outcome_already_set(
    mocker: MockerFixture,
) -> None:
    """Failure after a recorded outcome does not charge failure token_usage again."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    run.accumulator.outcome = mocker.MagicMock()
    consume = patch_observe_quota(mocker)

    with pytest.raises(RuntimeError, match="late failure"):
        async for _ in observe_turn(
            prepared, run, raising_events(RuntimeError("late failure"))
        ):
            pass

    consume.assert_not_called()


@pytest.mark.asyncio
async def test_observe_turn_cancel_after_result_charges_once(
    mocker: MockerFixture,
) -> None:
    """Result-event charge is not repeated when RunCancelled follows."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    outcome = mocker.MagicMock()
    summary = TurnSummary(token_usage=TokenCounter(input_tokens=2, output_tokens=2))
    consume = patch_observe_quota(mocker, summary)

    async def _native() -> AsyncIterator[Any]:
        async for event in stream_like_native_events(
            run,
            [AgentRunResultEvent(result=outcome)],
            error=RunCancelled("stopped"),
        ):
            yield event

    with pytest.raises(RunCancelled, match="stopped"):
        async for _ in observe_turn(prepared, run, _native()):
            pass

    assert run.accumulator.outcome is outcome
    consume.assert_called_once()
