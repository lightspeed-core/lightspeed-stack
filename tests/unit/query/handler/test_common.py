"""Tests for shared query handler agent-run helpers."""

from pydantic_ai import CancellationToken
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pytest_mock import MockerFixture

from conversations.agent_history.models import ResolvedAgentRun
from query.handler.common import stream_kwargs
from tests.unit.agent.execution.helpers import make_run
from tests.unit.query.handler.helpers import make_prepared


def test_stream_kwargs_uses_resolved_history(mocker: MockerFixture) -> None:
    """Query stream kwargs pass persisted history and run ids."""
    prepared = make_prepared()
    persisted = ModelRequest(parts=[UserPromptPart(content="old")])
    prepared.resolved = ResolvedAgentRun(
        message_history=[persisted],
        conversation_id="conv-id",
        run_id="run-1",
    )
    run = make_run(mocker, prepared)

    kwargs = stream_kwargs(prepared, run)

    assert kwargs.get("message_history") == [persisted]
    assert kwargs.get("conversation_id") == "conv-id"
    assert kwargs.get("run_id") == "run-1"
    assert kwargs.get("deps") is run.accumulator.deps
    assert kwargs.get("cancellation_token") is None


def test_stream_kwargs_includes_cancellation_token(mocker: MockerFixture) -> None:
    """Streaming runs forward the interrupt token to run_stream_events."""
    prepared = make_prepared()
    token = CancellationToken()
    prepared.cancellation_token = token
    run = make_run(mocker, prepared)

    kwargs = stream_kwargs(prepared, run)

    assert kwargs.get("cancellation_token") is token


def test_native_events_uses_registered_cancellation_token(
    mocker: MockerFixture,
) -> None:
    """stream_kwargs must see the token registered before native_events is built."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    mocker.patch("query.handler.streaming.register_stream")
    register_interrupt(prepared)
    iter_native = mocker.patch("query.handler.common.iter_native_agent_events")

    native_events(prepared, run)

    stream_kwargs_passed = iter_native.call_args.args[3]
    assert stream_kwargs_passed["cancellation_token"] is prepared.cancellation_token
