"""Unit tests for the query result projector (LCORE-4725)."""

from typing import Any, Optional

import pytest
from fastapi import HTTPException
from pydantic_ai import AgentRunError, AgentRunResultEvent
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import (
    FinishReason,
    FunctionToolResultEvent,
    ModelResponse,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.usage import RunUsage
from pytest_mock import MockerFixture

from models.common.agents import AgentTurnAccumulator
from models.common.turn_summary import TurnSummary
from query.projector import QueryResultProjector
from utils.token_counter import TokenCounter

from .test_event_stream import _events, _events_then_raise


def _projector(mocker: MockerFixture) -> QueryResultProjector:
    """Build a projector for one query turn, with the usage metrics stubbed."""
    mocker.patch("query.projector.result.extract_agent_token_usage", side_effect=_usage)
    return QueryResultProjector(
        conversation_id="123e4567-e89b-12d3-a456-426614174000",
        request_id="req-1",
        model_id="openai/gpt-x",
        endpoint_path="/v1/query",
        state=AgentTurnAccumulator(
            vector_store_ids=[], rag_id_mapping={}, turn_summary=TurnSummary()
        ),
    )


def _usage(usage: RunUsage, _model: str, _endpoint: str) -> Any:
    """Stand in for the metrics-recording usage extractor."""
    return TokenCounter(
        input_tokens=usage.input_tokens, output_tokens=usage.output_tokens
    )


def _run_result(
    mocker: MockerFixture,
    *,
    content: str = "Answer",
    finish_reason: Optional[FinishReason] = "stop",
    provider_details: Optional[dict[str, Any]] = None,
) -> Any:
    """Build a run result whose response carries the given text and finish reason."""
    result = mocker.MagicMock()
    result.response = ModelResponse(
        parts=[TextPart(content=content)],
        finish_reason=finish_reason,
        provider_response_id="resp-1",
        provider_details=provider_details,
    )
    result.usage = RunUsage(input_tokens=3, output_tokens=2, requests=1)
    return result


@pytest.mark.asyncio
async def test_happy_path_builds_the_query_turn(mocker: MockerFixture) -> None:
    """Text and two tool calls with their returns end up on the turn summary as today."""
    projector = _projector(mocker)
    summary = await projector.project(
        _events(
            [
                PartEndEvent(
                    index=0,
                    part=ToolCallPart(
                        tool_name="search",
                        args={"query": "OpenShift"},
                        tool_call_id="s-1",
                    ),
                ),
                PartEndEvent(
                    index=1,
                    part=ToolCallPart(
                        tool_name="fn", args={"x": 1}, tool_call_id="c-1"
                    ),
                ),
                FunctionToolResultEvent(
                    part=ToolReturnPart(
                        tool_name="search", content={"hits": 1}, tool_call_id="s-1"
                    )
                ),
                FunctionToolResultEvent(
                    part=ToolReturnPart(
                        tool_name="fn", content={"ok": True}, tool_call_id="c-1"
                    )
                ),
                PartStartEvent(index=2, part=TextPart(content="Ans")),
                PartDeltaEvent(index=2, delta=TextPartDelta(content_delta="wer")),
                PartEndEvent(index=2, part=TextPart(content="Answer")),
                AgentRunResultEvent(result=_run_result(mocker)),
            ]
        )
    )
    assert summary.llm_response == "Answer"
    assert summary.id == "resp-1"
    assert [call.id for call in summary.tool_calls] == ["s-1", "c-1"]
    assert [res.id for res in summary.tool_results] == ["s-1", "c-1"]
    assert (summary.token_usage.input_tokens, summary.token_usage.output_tokens) == (
        3,
        2,
    )
    assert projector.state.run_result is not None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("finish_reason", "status_code"),
    [("content_filter", 500), ("length", 413)],
)
async def test_non_success_finish_is_the_query_error(
    mocker: MockerFixture, finish_reason: str, status_code: int
) -> None:
    """A refusal or a length stop raises what /v1/query raises today."""
    projector = _projector(mocker)
    with pytest.raises(HTTPException) as exc_info:
        await projector.project(
            _events(
                [
                    AgentRunResultEvent(
                        result=_run_result(
                            mocker,
                            content="",
                            finish_reason=finish_reason,  # type: ignore[arg-type]
                        )
                    )
                ]
            )
        )
    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_agent_error_raises_the_mapped_error(mocker: MockerFixture) -> None:
    """An agent failure raises the mapped inference error instead of streaming it."""
    projector = _projector(mocker)
    with pytest.raises(HTTPException) as exc_info:
        await projector.project(
            _events_then_raise(
                [PartStartEvent(index=0, part=TextPart(content="Par"))],
                AgentRunError("boom"),
            )
        )
    assert exc_info.value.status_code == 500
    assert projector.error is not None


@pytest.mark.asyncio
async def test_cancelled_run_raises_the_cancelled_error(mocker: MockerFixture) -> None:
    """A run cancelled through its token is the cancelled error of the query path."""
    projector = _projector(mocker)
    with pytest.raises(HTTPException) as exc_info:
        await projector.project(_events_then_raise([], RunCancelled("cancelled")))
    assert exc_info.value.status_code == 500
    assert "cancelled" in str(exc_info.value.detail).lower()


@pytest.mark.asyncio
async def test_missing_run_result_is_the_generic_error(mocker: MockerFixture) -> None:
    """A stream that ends without a run result cannot build a turn."""
    projector = _projector(mocker)
    with pytest.raises(HTTPException) as exc_info:
        await projector.project(
            _events([PartStartEvent(index=0, part=TextPart(content="x"))])
        )
    assert exc_info.value.status_code == 500
