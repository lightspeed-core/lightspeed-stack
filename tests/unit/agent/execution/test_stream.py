"""Tests for native agent event streaming."""

from contextlib import nullcontext

import pytest
from pydantic_ai import AgentRunResultEvent
from pydantic_ai.exceptions import RunCancelled
from pytest_mock import MockerFixture

from agent.execution.stream import iter_native_agent_events
from tests.unit.agent.execution.helpers import (
    NativeStream,
    make_prepared,
    make_run,
    mock_agent_stream,
)
from utils.token_counter import TokenCounter


def _patch_span(mocker: MockerFixture) -> None:
    """Avoid requiring a real OpenTelemetry span in native-stream tests."""
    mocker.patch("agent.execution.stream.trace.use_span", return_value=nullcontext())


@pytest.mark.asyncio
async def test_iter_native_records_result_outcome(mocker: MockerFixture) -> None:
    """AgentRunResultEvent stores the completed run on the accumulator."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    outcome = mocker.MagicMock()
    mock_agent_stream(
        run,
        NativeStream([mocker.MagicMock(), AgentRunResultEvent(result=outcome)]),
    )
    _patch_span(mocker)

    events = [
        event async for event in iter_native_agent_events(prepared, run, "hi", {})
    ]

    assert isinstance(events[-1], AgentRunResultEvent)
    assert run.accumulator.outcome is outcome


@pytest.mark.asyncio
async def test_iter_native_cancel_records_outcome_when_empty(
    mocker: MockerFixture,
) -> None:
    """RunCancelled is stored only when no result event was seen."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    cancelled = RunCancelled("stopped")
    mock_agent_stream(run, NativeStream([], error=cancelled))
    _patch_span(mocker)

    with pytest.raises(RunCancelled, match="stopped"):
        async for _ in iter_native_agent_events(prepared, run, "hi", {}):
            pass

    assert run.accumulator.outcome is cancelled


@pytest.mark.asyncio
async def test_iter_native_cancel_preserves_completed_outcome(
    mocker: MockerFixture,
) -> None:
    """A later cancel does not overwrite a completed AgentRunResultEvent."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    outcome = mocker.MagicMock()
    mock_agent_stream(
        run,
        NativeStream(
            [AgentRunResultEvent(result=outcome)],
            error=RunCancelled("stopped"),
        ),
    )
    _patch_span(mocker)

    with pytest.raises(RunCancelled, match="stopped"):
        async for _ in iter_native_agent_events(prepared, run, "hi", {}):
            pass

    assert run.accumulator.outcome is outcome


@pytest.mark.asyncio
async def test_iter_native_failure_snaps_token_usage(mocker: MockerFixture) -> None:
    """Non-cancel failures copy usage onto the accumulator before re-raising."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    usage = mocker.MagicMock()
    snapped = TokenCounter(input_tokens=7, output_tokens=2)
    mock_agent_stream(
        run,
        NativeStream([], usage=usage, error=RuntimeError("model failed")),
    )
    extract = mocker.patch(
        "agent.execution.stream.extract_agent_token_usage",
        return_value=snapped,
    )
    _patch_span(mocker)

    with pytest.raises(RuntimeError, match="model failed"):
        async for _ in iter_native_agent_events(prepared, run, "hi", {}):
            pass

    extract.assert_called_once()
    assert extract.call_args.args[0] is usage
    assert run.accumulator.turn_summary.token_usage is snapped
