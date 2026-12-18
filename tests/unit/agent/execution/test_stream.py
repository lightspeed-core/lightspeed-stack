"""Tests for native agent event streaming."""

from contextlib import nullcontext

import pytest
from pydantic_ai import AgentRunResultEvent
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pytest_mock import MockerFixture

from agent.execution.stream import (
    iter_native_agent_events,
    repair_cancelled_outcome_markdown,
)
from agent.execution.turn_summary import build_turn_summary
from models.common.agents import AgentRunDeps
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
async def test_iter_native_cancel_repairs_open_markdown(mocker: MockerFixture) -> None:
    """RunCancelled stored on the accumulator has assistant markdown repaired."""
    prepared = make_prepared()
    run = make_run(mocker, prepared)
    text = "Answer\n```python\ndef x():\n    pass"
    response = ModelResponse(parts=[TextPart(content=text)], finish_reason="stop")
    cancelled = RunCancelled(
        "stopped",
        messages=[response],
        new_message_index=0,
        run_id="resp_cancel",
    )
    mock_agent_stream(run, NativeStream([], error=cancelled))
    _patch_span(mocker)

    with pytest.raises(RunCancelled, match="stopped"):
        async for _ in iter_native_agent_events(prepared, run, "hi", {}):
            pass

    assert response.parts[0].content.endswith("\n```")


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


class TestRepairCancelledOutcomeMarkdown:
    """Repair open markdown on cancelled pydantic-ai runs."""

    def test_repairs_last_assistant_text_part(self) -> None:
        """Open fences on the cancelled outcome are closed in place."""
        text = "Answer\n```python\ndef x():\n    pass"
        response = ModelResponse(parts=[TextPart(content=text)], finish_reason="stop")
        outcome = RunCancelled(
            "stopped",
            messages=[response],
            new_message_index=0,
            run_id="resp_cancel",
        )
        repair_cancelled_outcome_markdown(outcome)
        assert response.parts[0].content.endswith("\n```")

    def test_repairs_prior_response_when_last_has_no_text(self) -> None:
        """Tool-only trailing responses do not block repair on earlier text."""
        open_text = "Answer\n```python\ndef x():\n    pass"
        first = ModelResponse(
            parts=[TextPart(content=open_text)],
            finish_reason="tool_call",
        )
        second = ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name="search",
                    args={"q": "x"},
                    tool_call_id="call_1",
                )
            ],
            finish_reason="tool_call",
        )
        outcome = RunCancelled(
            "stopped",
            messages=[first, second],
            new_message_index=0,
            run_id="resp_cancel",
        )
        repair_cancelled_outcome_markdown(outcome)
        assert first.parts[0].content.endswith("\n```")
        assert second.parts[0].args == {"q": "x"}

    def test_repairs_trailing_text_part_after_tool_call(self) -> None:
        """Only the last text part in a response is repaired."""
        text = "Answer\n```python\ndef x():\n    pass"
        response = ModelResponse(
            parts=[
                TextPart(content="prefix"),
                ToolCallPart(
                    tool_name="search",
                    args={},
                    tool_call_id="call_1",
                ),
                TextPart(content=text),
            ],
            finish_reason="stop",
        )
        outcome = RunCancelled(
            "stopped",
            messages=[response],
            new_message_index=0,
            run_id="resp_cancel",
        )
        before_text = response.text
        repair_cancelled_outcome_markdown(outcome)
        assert response.text == f"{before_text}\n```"
        assert response.parts[2].content.endswith("\n```")

    def test_build_turn_summary_sees_repaired_text(self) -> None:
        """Turn summaries built after repair match persisted transcript text."""
        text = "Answer\n```python\ndef x():\n    pass"
        response = ModelResponse(parts=[TextPart(content=text)], finish_reason="stop")
        outcome = RunCancelled(
            "stopped",
            messages=[response],
            new_message_index=0,
            run_id="resp_cancel",
        )
        repair_cancelled_outcome_markdown(outcome)
        summary = build_turn_summary(
            outcome,
            AgentRunDeps(),
            model_id="openai/gpt-test",
            endpoint_path="/v1/query",
            vector_store_ids=[],
            rag_id_mapping={},
        )
        assert summary.llm_response.endswith("\n```")
