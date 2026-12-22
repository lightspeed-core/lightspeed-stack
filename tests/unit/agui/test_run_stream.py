"""Unit tests for starting AG-UI agent runs and recording their results."""

from datetime import UTC, datetime
from typing import Any, Final, Optional

import pytest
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
    )


def test_client_mode_runs_without_server_state(mocker: MockerFixture) -> None:
    """Client mode passes only the completion hook and deps to the adapter."""
    _patch(mocker)
    adapter = mocker.Mock()

    stream = _start(adapter, None)

    assert stream is adapter.run_stream.return_value
    adapter.run_stream.assert_called_once()
    kwargs = adapter.run_stream.call_args.kwargs
    assert set(kwargs) == {"on_complete", "deps"}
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

    stream = _start(adapter, _resolved_run(conversation_id))

    assert stream is adapter.run_stream.return_value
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
