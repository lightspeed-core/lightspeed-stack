"""Tests for generic agent run flows."""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from pydantic_ai.exceptions import RunCancelled
from pytest_mock import MockerFixture

from agent.execution.execute import run_agent, stream_agent_run
from agent.execution.observe import observe_turn
from agent.execution.prepared import AgentRun
from tests.unit.agent.execution.helpers import (
    SwallowingProjector,
    empty_trailer,
    make_prepared,
    make_run,
    patch_observe_quota,
    raising_events,
)
from utils.otel_tracing import SpanEvents


class _RaisingProjector(SwallowingProjector):
    """Projector that lets native exceptions propagate."""

    def transform_stream(self, stream: AsyncIterator[Any]) -> AsyncIterator[str]:
        """Re-yield one chunk per native event."""

        async def _events() -> AsyncIterator[str]:
            async for _event in stream:
                yield "ok"

        return _events()


async def _empty_native(*_args: object) -> AsyncIterator[Any]:
    """Yield no native events."""
    return
    yield  # pragma: no cover — marks this as an async generator


def _start(mocker: MockerFixture, projector: Any) -> Any:
    """Return a start callback that builds a run with the given projector."""

    async def start(prepared: Any, accumulator: Any) -> AgentRun[Any]:
        return make_run(mocker, prepared, projector=projector, accumulator=accumulator)

    return start


async def _end_trailer(*_args: object) -> AsyncIterator[str]:
    """Yield a single trailer chunk."""
    yield "end"


@pytest.mark.asyncio
async def test_run_agent_happy_path_finalizes(mocker: MockerFixture) -> None:
    """A drained native stream returns the finalize value without on_error."""
    prepared = make_prepared()
    on_error = mocker.MagicMock()
    on_success = mocker.MagicMock()
    finalize = mocker.AsyncMock(return_value="done")
    span_event = mocker.patch("agent.execution.execute.add_span_event")

    result = await run_agent(
        prepared,
        start=_start(mocker, SwallowingProjector()),
        native_events=_empty_native,
        observe=observe_turn,
        finalize=finalize,
        on_error=on_error,
        on_success=on_success,
    )

    assert result == "done"
    on_error.assert_not_called()
    on_success.assert_called_once()
    finalize.assert_awaited_once()
    span_event.assert_called_once_with(
        prepared.root_span, SpanEvents.LLM_RESPONSE_COMPLETED
    )


@pytest.mark.asyncio
async def test_run_agent_swallowed_error_runs_on_error(mocker: MockerFixture) -> None:
    """Projector-swallowed native failures still reach on_error via observe_turn."""
    prepared = make_prepared()
    on_error = mocker.MagicMock()
    on_success = mocker.MagicMock()
    finalize = mocker.AsyncMock(return_value="done")
    patch_observe_quota(mocker)

    result = await run_agent(
        prepared,
        start=_start(mocker, SwallowingProjector()),
        native_events=lambda *_args: raising_events(RuntimeError("boom")),
        observe=observe_turn,
        finalize=finalize,
        on_error=on_error,
        on_success=on_success,
    )

    assert result == "done"
    on_error.assert_called_once()
    on_success.assert_not_called()
    assert isinstance(on_error.call_args.args[2], RuntimeError)
    finalize.assert_awaited_once()


@pytest.mark.asyncio
async def test_run_agent_propagated_error_skips_finalize(
    mocker: MockerFixture,
) -> None:
    """A projector that re-raises still runs on_error and does not finalize."""
    prepared = make_prepared()
    on_error = mocker.MagicMock()
    on_success = mocker.MagicMock()
    finalize = mocker.AsyncMock()

    with pytest.raises(RuntimeError, match="boom"):
        await run_agent(
            prepared,
            start=_start(mocker, _RaisingProjector()),
            native_events=lambda *_args: raising_events(RuntimeError("boom")),
            observe=observe_turn,
            finalize=finalize,
            on_error=on_error,
            on_success=on_success,
        )

    on_error.assert_called_once()
    on_success.assert_not_called()
    finalize.assert_not_awaited()
    run = on_error.call_args.args[1]
    assert isinstance(run.accumulator.error, RuntimeError)


@pytest.mark.asyncio
async def test_stream_happy_path_appends_trailer(mocker: MockerFixture) -> None:
    """A drained stream encodes projected events then the trailer."""
    prepared = make_prepared()
    on_error = mocker.MagicMock()
    on_success = mocker.MagicMock()
    finalize = mocker.AsyncMock()

    response = await stream_agent_run(
        prepared,
        start=_start(mocker, SwallowingProjector()),
        native_events=_empty_native,
        observe=observe_turn,
        finalize=finalize,
        trailer=_end_trailer,
        on_error=on_error,
        on_success=on_success,
        media_type="text/event-stream",
    )
    chunks = [chunk async for chunk in response.body_iterator]

    assert chunks == ["end"]
    on_error.assert_not_called()
    on_success.assert_called_once()
    finalize.assert_awaited_once()


@pytest.mark.asyncio
async def test_stream_swallowed_error_runs_on_error(mocker: MockerFixture) -> None:
    """A projector that streams the error still invokes on_error after observe_turn."""
    prepared = make_prepared()
    on_error = mocker.MagicMock()
    on_success = mocker.MagicMock()
    finalize = mocker.AsyncMock()
    patch_observe_quota(mocker)

    response = await stream_agent_run(
        prepared,
        start=_start(mocker, SwallowingProjector()),
        native_events=lambda *_args: raising_events(RuntimeError("boom")),
        observe=observe_turn,
        finalize=finalize,
        trailer=empty_trailer,
        on_error=on_error,
        on_success=on_success,
        media_type="text/event-stream",
    )
    chunks = [chunk async for chunk in response.body_iterator]

    assert chunks == ["error"]
    on_error.assert_called_once()
    on_success.assert_not_called()
    assert isinstance(on_error.call_args.args[2], RuntimeError)
    finalize.assert_awaited_once()
    run = on_error.call_args.args[1]
    assert isinstance(run.accumulator.error, RuntimeError)


@pytest.mark.asyncio
async def test_stream_swallowed_cancel_does_not_run_on_error(
    mocker: MockerFixture,
) -> None:
    """Interrupted runs are streamed by the projector without the error hook."""
    prepared = make_prepared()
    on_error = mocker.MagicMock()
    on_success = mocker.MagicMock()
    finalize = mocker.AsyncMock()

    response = await stream_agent_run(
        prepared,
        start=_start(mocker, SwallowingProjector()),
        native_events=lambda *_args: raising_events(RunCancelled("stopped")),
        observe=observe_turn,
        finalize=finalize,
        trailer=empty_trailer,
        on_error=on_error,
        on_success=on_success,
        media_type="text/event-stream",
    )
    chunks = [chunk async for chunk in response.body_iterator]

    assert chunks == ["error"]
    on_error.assert_not_called()
    on_success.assert_called_once()
    finalize.assert_awaited_once()


@pytest.mark.asyncio
async def test_stream_propagated_error_skips_finalize(mocker: MockerFixture) -> None:
    """A projector that re-raises during the body still runs on_error."""
    prepared = make_prepared()
    on_error = mocker.MagicMock()
    on_success = mocker.MagicMock()
    finalize = mocker.AsyncMock()

    response = await stream_agent_run(
        prepared,
        start=_start(mocker, _RaisingProjector()),
        native_events=lambda *_args: raising_events(RuntimeError("boom")),
        observe=observe_turn,
        finalize=finalize,
        trailer=empty_trailer,
        on_error=on_error,
        on_success=on_success,
        media_type="text/event-stream",
    )

    with pytest.raises(RuntimeError, match="boom"):
        async for _ in response.body_iterator:
            pass

    on_error.assert_called_once()
    on_success.assert_not_called()
    finalize.assert_not_awaited()
    assert isinstance(on_error.call_args.args[1].accumulator.error, RuntimeError)
