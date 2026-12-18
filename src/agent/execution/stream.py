"""Native pydantic-ai event streaming for an in-flight agent run."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import replace
from typing import Optional

from opentelemetry import trace
from pydantic_ai import AgentRunResultEvent
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import ModelResponse, ModelResponsePart, TextPart, UserContent
from pydantic_ai.ui import NativeEvent

from agent.execution.prepared import (
    AgentRun,
    AgentStreamKwargs,
    PreparedRun,
    ProjectorT,
)
from utils.agents.query import extract_agent_token_usage
from utils.markdown_repair import close_open_markdown


def repair_cancelled_outcome_markdown(outcome: RunCancelled) -> None:
    """Close open markdown on the trailing assistant text in each new response.

    Args:
        outcome: Cancelled agent run from pydantic-ai.

    Returns:
        None. Message parts on the outcome are updated in place.

    """
    for message in outcome.new_messages():
        if not isinstance(message, ModelResponse):
            continue
        parts: list[ModelResponsePart] = list(message.parts)
        for index in range(len(parts) - 1, -1, -1):
            part = parts[index]
            if isinstance(part, TextPart) and part.content:
                parts[index] = replace(
                    part,
                    content=part.content + close_open_markdown(part.content),
                )
                message.parts = parts
                break


async def iter_native_agent_events(
    prepared: PreparedRun,
    run: AgentRun[ProjectorT],
    prompt: Optional[str | Sequence[UserContent]],
    stream_kwargs: AgentStreamKwargs,
) -> AsyncIterator[NativeEvent]:
    """Yield native agent events under the inference trace span.

    Args:
        prepared: Resolved state for the run.
        run: In-flight agent run.
        prompt: User prompt passed to run_stream_events.
        stream_kwargs: Keyword arguments for run_stream_events.

    Yields:
        Native agent stream events, including the terminal result event.

    Raises:
        RunCancelled: Re-raised after recording cancel when no result exists.
        Exception: Re-raised after snapping token usage from the native run.

    """
    with trace.use_span(  # pylint: disable=not-context-manager
        run.inference_span, end_on_exit=False
    ):
        async with run.agent.run_stream_events(prompt, **stream_kwargs) as native:
            try:
                async for event in native:
                    if isinstance(event, AgentRunResultEvent):
                        run.accumulator.outcome = event.result
                    yield event
            except RunCancelled as cancelled:
                if run.accumulator.outcome is None:
                    repair_cancelled_outcome_markdown(cancelled)
                    run.accumulator.outcome = cancelled
                raise
            except Exception:
                run.accumulator.turn_summary.token_usage = extract_agent_token_usage(
                    native.usage,
                    prepared.settings.model_id,
                    prepared.endpoint_path,
                )
                raise
