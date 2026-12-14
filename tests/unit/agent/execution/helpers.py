"""Builders for agent execution unit tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, Optional, cast

from opentelemetry import trace
from pydantic_ai import AgentRunResultEvent
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import ModelMessage
from pydantic_ai.run import AgentRunResult
from pydantic_ai.usage import RunUsage
from pytest_mock import MockerFixture

from agent.execution.accumulator import TurnAccumulator
from agent.execution.prepared import AgentRun, PreparedRun
from agent.execution.projector import AgentEventProjector
from agent.types.settings.agent import AgentSettings
from agent.types.settings.knowledge import KnowledgeSettings, KnowledgeSourceSettings
from authentication.interface import AuthTuple
from conversations.agent_history.models import ResolvedAgentRun

MOCK_AUTH: AuthTuple = ("mock_user_id", "mock_username", False, "mock_token")


def _mock_agent(mocker: MockerFixture) -> Any:
    """Return a mock pydantic-ai agent for AgentRun construction."""
    return mocker.MagicMock()


def _recording_span(mocker: MockerFixture) -> Any:
    """Return a mock inference span that reports is_recording=True."""
    span = mocker.MagicMock()
    span.is_recording.return_value = True
    return span


def mock_agent_stream(run: AgentRun[Any], native_stream: NativeStream) -> None:
    """Attach a native stream to the run agent mock."""
    cast(Any, run.agent).run_stream_events.return_value = native_stream


def make_prepared(
    *,
    root_span: Optional[Any] = None,
    generate_topic_summary: bool = False,
) -> PreparedRun:
    """Build shared prepared-run state with stable ids for execution tests."""
    settings = AgentSettings(
        provider="openai",
        model="gpt-test",
        knowledge=KnowledgeSettings(
            sources=[
                KnowledgeSourceSettings(id="alpha", enabled=True),
                KnowledgeSourceSettings(id="beta", enabled=False),
            ]
        ),
    )
    return PreparedRun(
        settings=settings,
        resolved=ResolvedAgentRun(
            run_id="resp_test",
            conversation_id="conv_test",
            message_history=[],
        ),
        auth=MOCK_AUTH,
        generate_topic_summary=generate_topic_summary,
        started_at=datetime.now(UTC),
        endpoint_path="/v1/query",
        root_span=root_span if root_span is not None else trace.INVALID_SPAN,
        available_quotas={},
    )


def make_run(
    mocker: MockerFixture,
    prepared: PreparedRun,
    *,
    projector: Any = None,
    accumulator: Any = None,
) -> AgentRun[Any]:
    """Build an in-flight run with a recording inference span."""
    return AgentRun(
        agent=cast(Any, _mock_agent(mocker)),
        projector=projector if projector is not None else mocker.MagicMock(),
        accumulator=(
            accumulator
            if accumulator is not None
            else TurnAccumulator.from_prepared(prepared)
        ),
        inference_span=cast(Any, _recording_span(mocker)),
        inference_start_time=0.0,
    )


def make_agent_run_outcome(
    mocker: MockerFixture,
    messages: list[ModelMessage],
    *,
    run_id: str = "run-1",
) -> AgentRunResult[Any]:
    """Build a mock completed agent run for turn-summary tests."""
    outcome = mocker.MagicMock(spec=AgentRunResult)
    outcome.new_messages.return_value = messages
    outcome.usage = RunUsage(input_tokens=2, output_tokens=1, requests=1)
    outcome.run_id = run_id
    return outcome


async def stream_like_native_events(
    run: AgentRun[Any],
    events: list[Any],
    *,
    error: Optional[Exception] = None,
) -> AsyncIterator[Any]:
    """Yield native events with the same outcome side effects as stream.py."""
    try:
        for event in events:
            if isinstance(event, AgentRunResultEvent):
                run.accumulator.outcome = event.result
            yield event
        if error is not None:
            raise error
    except RunCancelled as cancelled:
        if run.accumulator.outcome is None:
            run.accumulator.outcome = cancelled
        raise


async def raising_events(error: Exception) -> AsyncIterator[Any]:
    """Raise before yielding any native events."""
    raise error
    yield  # pragma: no cover — marks this as an async generator


async def empty_trailer(*_args: object) -> AsyncIterator[str]:
    """Yield no trailer chunks."""
    return
    yield  # pragma: no cover — marks this as an async generator


class NativeStream:
    """Async context manager that yields native events, then optionally fails."""

    def __init__(
        self,
        events: list[Any],
        *,
        usage: Any = None,
        error: Optional[Exception] = None,
    ) -> None:
        """Configure events and optional post-yield error or usage."""
        self._events = events
        self.usage = usage
        self._error = error

    async def __aenter__(self) -> NativeStream:
        """Enter the fake native stream context."""
        return self

    async def __aexit__(self, *_args: object) -> None:
        """Leave the fake native stream context."""
        return

    def __aiter__(self) -> AsyncIterator[Any]:
        """Iterate configured native events."""
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[Any]:
        for event in self._events:
            yield event
        if self._error is not None:
            raise self._error


def patch_observe_quota(mocker: MockerFixture, summary: Optional[Any] = None) -> Any:
    """Stub summary construction and return the consume_run_tokens mock."""
    if summary is not None:
        mocker.patch(
            "agent.execution.observe.build_turn_summary",
            return_value=summary,
        )
    mocker.patch(
        "agent.execution.observe.configuration",
        SimpleNamespace(rag_id_mapping={}),
    )
    return mocker.patch("agent.execution.observe.consume_run_tokens")


class SwallowingProjector(AgentEventProjector[str]):
    """Projector that turns native exceptions into a streamed error event."""

    def transform_stream(self, stream: AsyncIterator[Any]) -> AsyncIterator[str]:
        """Drain native events and emit error instead of raising."""

        async def _events() -> AsyncIterator[str]:
            try:
                async for _event in stream:
                    yield "ok"
            except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
                yield "error"

        return _events()

    def encode_event(self, event: str) -> str:
        """Encode a projected event as a chunk."""
        return event

    async def consume(self, stream: AsyncIterator[Any]) -> None:
        """Drain native events through transform_stream."""
        async for _ in self.transform_stream(stream):
            pass
