"""Unit tests for StepPersistence handling of runs paused on deferred tool calls."""

from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
from ag_ui.core import Message, RunAgentInput, Tool, ToolMessage, UserMessage
from pydantic_ai import Agent
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import (
    AgentInfo,
    DeltaToolCall,
    DeltaToolCalls,
    FunctionModel,
)
from pydantic_ai_harness.step_persistence import InMemoryStepStore, StepPersistence

from agui.adapter import HistoryAwareAGUIAdapter
from conversations.agent_history.history import load_conversation_history
from conversations.agent_history.step_persistence import (
    DeferredAwareStepPersistence,
)

CONVERSATION_ID = "conv_123e4567-e89b-12d3-a456-426614174000"
CALL_ID = "call_frontend"
FRONTEND_TOOL = Tool(
    name="get_current_time",
    description="Return the current time.",
    parameters={"type": "object", "properties": {}},
)


class _ScriptedModel:
    """Model that calls the frontend tool first, then answers with text."""

    def __init__(self) -> None:
        """Start with no recorded requests."""
        self.requests: list[list[ModelMessage]] = []

    async def stream(
        self, messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        """Call the tool on the first request and reply with text afterwards."""
        self.requests.append(list(messages))
        if len(self.requests) == 1:
            yield {
                0: DeltaToolCall(
                    name=FRONTEND_TOOL.name, json_args="{}", tool_call_id=CALL_ID
                )
            }
        else:
            yield "It is noon."


def _run_input(run_id: str, messages: Sequence[Message]) -> RunAgentInput:
    """Build AG-UI run input that offers the frontend tool."""
    return RunAgentInput(
        thread_id=CONVERSATION_ID,
        run_id=run_id,
        state=None,
        messages=list(messages),
        tools=[FRONTEND_TOOL],
        context=[],
        forwarded_props=None,
    )


async def _run_turn(
    agent: Agent[None, Any],
    run_id: str,
    messages: Sequence[Message],
    history: list[ModelMessage],
) -> None:
    """Run one server-mode AG-UI turn to completion."""
    adapter = HistoryAwareAGUIAdapter(
        agent=agent,
        run_input=_run_input(run_id, messages),
        stored_history=history,
    )
    async for _event in adapter.run_stream(
        message_history=history, conversation_id=CONVERSATION_ID, run_id=run_id
    ):
        pass


def _ends_with_open_tool_call(history: list[ModelMessage]) -> bool:
    """Return whether history ends with a response calling the frontend tool."""
    last = history[-1]
    return isinstance(last, ModelResponse) and any(
        isinstance(part, ToolCallPart) and part.tool_call_id == CALL_ID
        for part in last.parts
    )


@pytest.mark.asyncio
async def test_harness_does_not_save_run_paused_on_deferred_tool() -> None:
    """The plain harness capability saves nothing for a paused run.

    This is the gap DeferredAwareStepPersistence fills. If this test fails
    after a harness upgrade, the harness may now save such runs itself and
    the subclass may no longer be needed.
    """
    store = InMemoryStepStore()
    model = _ScriptedModel()
    agent: Agent[None, Any] = Agent(
        FunctionModel(stream_function=model.stream),
        capabilities=[StepPersistence(store=store)],
    )

    await _run_turn(
        agent, "run-1", [UserMessage(id="u1", content="What time is it?")], []
    )

    assert not await load_conversation_history(store, CONVERSATION_ID)


@pytest.mark.asyncio
async def test_paused_run_is_saved_and_continued_with_tool_result() -> None:
    """A run paused on a frontend tool is saved and continued by its result."""
    store = InMemoryStepStore()
    model = _ScriptedModel()
    agent: Agent[None, Any] = Agent(
        FunctionModel(stream_function=model.stream),
        capabilities=[DeferredAwareStepPersistence(store=store)],
    )

    await _run_turn(
        agent, "run-1", [UserMessage(id="u1", content="What time is it?")], []
    )

    history = await load_conversation_history(store, CONVERSATION_ID)
    assert history
    assert _ends_with_open_tool_call(history)
    snapshot = await store.latest_snapshot(run_id="run-1", include_interrupted=True)
    assert snapshot is not None
    assert snapshot.state == "interrupted"

    await _run_turn(
        agent,
        "run-2",
        [ToolMessage(id="t1", tool_call_id=CALL_ID, content="12:00")],
        history,
    )

    # The model received the stored tool call followed by its result.
    sent = model.requests[-1]
    assert _ends_with_open_tool_call(sent[:-1])
    last_request = sent[-1]
    assert isinstance(last_request, ModelRequest)
    returns = [part for part in last_request.parts if isinstance(part, ToolReturnPart)]
    assert [part.tool_call_id for part in returns] == [CALL_ID]
    assert returns[0].content == "12:00"

    # The finished turn is saved through the harness's normal path.
    final = await store.latest_snapshot(run_id="run-2")
    assert final is not None
    assert final.state == "complete"
    assert isinstance(final.messages[-1], ModelResponse)


@pytest.mark.asyncio
async def test_run_without_deferred_tools_saves_once() -> None:
    """A run that ends normally gets only the harness's own snapshot."""
    store = InMemoryStepStore()

    async def reply(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str]:
        yield "Hello!"

    agent: Agent[None, Any] = Agent(
        FunctionModel(stream_function=reply),
        capabilities=[DeferredAwareStepPersistence(store=store)],
    )

    await _run_turn(agent, "run-1", [UserMessage(id="u1", content="Hi")], [])

    snapshot = await store.latest_snapshot(run_id="run-1")
    assert snapshot is not None
    assert snapshot.state == "complete"
    interrupted = await store.latest_snapshot(run_id="run-1", include_interrupted=True)
    assert interrupted == snapshot
