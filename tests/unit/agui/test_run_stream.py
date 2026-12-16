"""Unit tests for starting AG-UI agent runs and recording their results."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Final, Optional

import pytest
from opentelemetry import trace
from pydantic_ai import RunUsage
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart
from pytest_mock import MockerFixture, MockType

from agui.run_stream import run_agui_stream
from conversations.agent_history.models import ResolvedAgentRun
from models.common.agents import AgentRunDeps

USER_ID: Final[str] = "user-1"
PROVIDER_ID: Final[str] = "openai"
MODEL_ID: Final[str] = "gpt-5.2"
CONVERSATION_UUID: Final[str] = "123e4567-e89b-12d3-a456-426614174000"
RUN_ID: Final[str] = "run-1"
STARTED_AT: Final[datetime] = datetime(2026, 12, 9, 10, 0, 0, tzinfo=UTC)
HISTORY: Final[list[ModelMessage]] = [
    ModelRequest(parts=[UserPromptPart(content="hi")])
]
USAGE: Final[RunUsage] = RunUsage(input_tokens=10, output_tokens=5, requests=1)


def _resolved_run(conversation_id: Optional[str]) -> ResolvedAgentRun:
    """Build a resolved server-mode run with fixed history and run id."""
    return ResolvedAgentRun(
        run_id=RUN_ID,
        conversation_id=conversation_id,
        message_history=list(HISTORY),
    )


def _patch(mocker: MockerFixture) -> tuple[MockType, MockType]:
    """Patch the completion recorders and the clock in ``agui.run_stream``."""
    record_usage = mocker.patch("agui.run_stream.record_run_token_usage")
    record_persistence = mocker.patch("agui.run_stream.record_run_persistence")
    clock = mocker.patch("agui.run_stream.datetime")
    clock.now.return_value = STARTED_AT
    return record_usage, record_persistence


def _start(adapter: MockType, resolved_run: Optional[ResolvedAgentRun]) -> Any:
    """Call ``run_agui_stream`` with the shared user, provider, and model ids."""
    return run_agui_stream(
        adapter,
        user_id=USER_ID,
        provider_id=PROVIDER_ID,
        model_id=MODEL_ID,
        resolved_run=resolved_run,
        root_span=trace.INVALID_SPAN,
    )


def test_client_mode_runs_without_server_state(mocker: MockerFixture) -> None:
    """Client mode passes only the run hooks and deps to the adapter.

    The run is started when ``run_agui_stream`` is called, not when the
    returned stream is first iterated.
    """
    _patch(mocker)
    adapter = mocker.Mock()

    _start(adapter, None)

    adapter.run_stream.assert_called_once()
    kwargs = adapter.run_stream.call_args.kwargs
    assert set(kwargs) == {"on_complete", "on_cancel", "deps"}
    assert isinstance(kwargs["deps"], AgentRunDeps)


@pytest.mark.parametrize(
    "conversation_id",
    [f"conv_{CONVERSATION_UUID}", CONVERSATION_UUID],
    ids=["prefixed", "unprefixed"],
)
def test_server_mode_passes_history_and_ids_unchanged(
    mocker: MockerFixture, conversation_id: str
) -> None:
    """Server mode passes stored history, the conversation id as resolved, and run id."""
    _patch(mocker)
    adapter = mocker.Mock()

    _start(adapter, _resolved_run(conversation_id))

    kwargs = adapter.run_stream.call_args.kwargs
    assert kwargs["message_history"] == HISTORY
    assert kwargs["conversation_id"] == conversation_id
    assert kwargs["run_id"] == RUN_ID
    assert isinstance(kwargs["deps"], AgentRunDeps)


def test_server_mode_without_conversation_id_passes_none(
    mocker: MockerFixture,
) -> None:
    """A resolved run without a conversation id passes None to the adapter."""
    _patch(mocker)
    adapter = mocker.Mock()

    _start(adapter, _resolved_run(None))

    assert adapter.run_stream.call_args.kwargs["conversation_id"] is None


def test_client_mode_completion_records_usage_only(mocker: MockerFixture) -> None:
    """On completion in client mode, token usage is recorded but not persisted."""
    record_usage, record_persistence = _patch(mocker)
    adapter = mocker.Mock()
    run_result = mocker.Mock()

    _start(adapter, None)
    adapter.run_stream.call_args.kwargs["on_complete"](run_result)

    record_usage.assert_called_once_with(
        run_result.usage, USER_ID, PROVIDER_ID, MODEL_ID
    )
    record_persistence.assert_not_called()


def test_server_mode_completion_records_usage_and_persists(
    mocker: MockerFixture,
) -> None:
    """On completion in server mode, usage is recorded and the run persisted.

    The client's messages, sanitized the same way the adapter sanitizes them
    before the run, are passed as the turn's input, because the adapter sends
    them to the agent as history and ``new_messages()`` leaves them out.
    """
    record_usage, record_persistence = _patch(mocker)
    adapter = mocker.Mock()
    adapter.messages = [ModelRequest(parts=[UserPromptPart(content="new question")])]
    sanitized_messages = [
        ModelRequest(parts=[UserPromptPart(content="sanitized question")])
    ]
    adapter.sanitize_messages.return_value = sanitized_messages
    run_result = mocker.Mock()
    resolved_run = _resolved_run(f"conv_{CONVERSATION_UUID}")

    _start(adapter, resolved_run)
    kwargs = adapter.run_stream.call_args.kwargs
    kwargs["on_complete"](run_result)

    record_usage.assert_called_once_with(
        run_result.usage, USER_ID, PROVIDER_ID, MODEL_ID
    )
    record_persistence.assert_called_once_with(
        run_result,
        user_id=USER_ID,
        resolved_run=resolved_run,
        started_at=STARTED_AT.isoformat(),
        deps=kwargs["deps"],
        provider_id=PROVIDER_ID,
        model_id=MODEL_ID,
        input_messages=sanitized_messages,
    )
    adapter.sanitize_messages.assert_called_once_with(
        adapter.messages, deferred_tool_results=adapter.deferred_tool_results
    )


async def _stream(
    events: list[Any], error: Optional[BaseException] = None
) -> AsyncIterator[Any]:
    """Yield ``events``, then raise ``error`` if one is given."""
    for event in events:
        yield event
    if error is not None:
        raise error


async def _consume(stream: AsyncIterator[Any]) -> list[Any]:
    """Collect every event from ``stream``."""
    return [event async for event in stream]


def _cancelled_run() -> RunCancelled:
    """Build a cancelled run carrying fixed usage."""
    return RunCancelled("The agent run was cancelled.", usage=USAGE)


async def test_stream_passes_events_through(mocker: MockerFixture) -> None:
    """The adapter's events are yielded unchanged and nothing extra is recorded."""
    record_usage, record_persistence = _patch(mocker)
    adapter = mocker.Mock()
    events = [mocker.sentinel.first, mocker.sentinel.second]
    adapter.run_stream.return_value = _stream(events)

    assert await _consume(_start(adapter, None)) == events
    record_usage.assert_not_called()
    record_persistence.assert_not_called()


def test_client_mode_first_party_cancel_records_usage_only(
    mocker: MockerFixture,
) -> None:
    """A run cancelled by our own code in client mode is charged, not persisted."""
    record_usage, record_persistence = _patch(mocker)
    adapter = mocker.Mock()
    cancelled = _cancelled_run()

    _start(adapter, None)
    adapter.run_stream.call_args.kwargs["on_cancel"](cancelled)

    record_usage.assert_called_once_with(USAGE, USER_ID, PROVIDER_ID, MODEL_ID)
    record_persistence.assert_not_called()


def test_server_mode_first_party_cancel_persists_cancelled_run(
    mocker: MockerFixture,
) -> None:
    """A run cancelled by our own code in server mode is charged and persisted."""
    record_usage, record_persistence = _patch(mocker)
    adapter = mocker.Mock()
    cancelled = _cancelled_run()
    resolved_run = _resolved_run(f"conv_{CONVERSATION_UUID}")

    _start(adapter, resolved_run)
    kwargs = adapter.run_stream.call_args.kwargs
    kwargs["on_cancel"](cancelled)

    record_usage.assert_called_once_with(USAGE, USER_ID, PROVIDER_ID, MODEL_ID)
    record_persistence.assert_called_once_with(
        cancelled,
        user_id=USER_ID,
        resolved_run=resolved_run,
        started_at=STARTED_AT.isoformat(),
        deps=kwargs["deps"],
        provider_id=PROVIDER_ID,
        model_id=MODEL_ID,
        input_messages=adapter.sanitize_messages.return_value,
    )


async def test_first_party_cancel_is_recorded_once(mocker: MockerFixture) -> None:
    """A run the adapter ends through ``on_cancel`` is not recorded again.

    The adapter handles ``RunCancelled`` itself and ends the stream normally,
    so the wrapping generator sees no ``CancelledError``.
    """
    record_usage, _ = _patch(mocker)
    adapter = mocker.Mock()
    cancelled = _cancelled_run()

    async def cancelling_stream(**kwargs: Any) -> AsyncIterator[Any]:
        """Stand in for the adapter ending a run through ``on_cancel``."""
        kwargs["on_cancel"](cancelled)
        yield mocker.sentinel.run_finished

    adapter.run_stream.side_effect = cancelling_stream

    assert await _consume(_start(adapter, None)) == [mocker.sentinel.run_finished]
    record_usage.assert_called_once_with(USAGE, USER_ID, PROVIDER_ID, MODEL_ID)


async def test_external_cancellation_records_run_and_reraises(
    mocker: MockerFixture,
) -> None:
    """A client disconnect records the run's state, then keeps propagating."""
    record_usage, record_persistence = _patch(mocker)
    adapter = mocker.Mock()
    cancelled = _cancelled_run()
    error = asyncio.CancelledError()
    from_cancellation = mocker.patch.object(
        RunCancelled, "from_cancellation", return_value=cancelled
    )
    adapter.run_stream.return_value = _stream([mocker.sentinel.event], error)
    resolved_run = _resolved_run(f"conv_{CONVERSATION_UUID}")

    with pytest.raises(asyncio.CancelledError) as raised:
        await _consume(_start(adapter, resolved_run))

    assert raised.value is error
    from_cancellation.assert_called_once_with(error)
    record_usage.assert_called_once_with(USAGE, USER_ID, PROVIDER_ID, MODEL_ID)
    record_persistence.assert_called_once()
    assert record_persistence.call_args.args == (cancelled,)


async def test_external_cancellation_without_run_state_records_nothing(
    mocker: MockerFixture,
) -> None:
    """A cancellation with no run state attached is re-raised without recording."""
    record_usage, record_persistence = _patch(mocker)
    adapter = mocker.Mock()
    adapter.run_stream.return_value = _stream([], asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        await _consume(_start(adapter, _resolved_run(f"conv_{CONVERSATION_UUID}")))

    record_usage.assert_not_called()
    record_persistence.assert_not_called()


async def test_external_cancellation_recording_failure_still_reraises(
    mocker: MockerFixture,
) -> None:
    """A failure while recording is logged and does not replace the cancellation."""
    record_usage, _ = _patch(mocker)
    record_usage.side_effect = RuntimeError("unexpected")
    logger = mocker.patch("agui.run_stream.logger")
    mocker.patch.object(
        RunCancelled, "from_cancellation", return_value=_cancelled_run()
    )
    adapter = mocker.Mock()
    adapter.run_stream.return_value = _stream([], asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        await _consume(_start(adapter, None))

    logger.exception.assert_called_once()


async def test_closing_stream_early_closes_adapter_stream(
    mocker: MockerFixture,
) -> None:
    """Closing the returned stream early also closes the adapter's stream.

    ``async for`` does not close the stream it loops over when the wrapping
    generator is closed at its ``yield``, so the wrapper closes it itself.
    """
    record_usage, _ = _patch(mocker)
    adapter = mocker.Mock()
    closed = []

    async def endless_stream() -> AsyncIterator[Any]:
        """Yield forever, noting when the generator is closed."""
        try:
            while True:
                yield mocker.sentinel.event
        finally:
            closed.append(True)

    adapter.run_stream.return_value = endless_stream()
    stream = _start(adapter, None)

    assert await anext(stream) is mocker.sentinel.event
    await stream.aclose()

    assert closed == [True]
    record_usage.assert_not_called()
