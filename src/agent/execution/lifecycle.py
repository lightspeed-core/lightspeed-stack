"""Agent construction and inference span handles."""

from __future__ import annotations

import time

from opentelemetry import trace

from agent.execution.accumulator import TurnAccumulator
from agent.execution.prepared import AgentRun, PreparedRun, ProjectorT
from agent.factory import AgentFactory
from utils.otel_tracing import (
    SpanAttributes,
    SpanEvents,
    add_span_event,
    set_span_attributes,
)

tracer = trace.get_tracer(__name__)


def start_inference_span(prepared: PreparedRun) -> trace.Span:
    """Start the LLM inference span for a run."""
    inference_span = tracer.start_span(
        "llm.inference",
        context=trace.set_span_in_context(prepared.root_span),
    )
    set_span_attributes(
        inference_span,
        {
            SpanAttributes.LLM_MODEL_ID: prepared.settings.model,
            SpanAttributes.LLM_PROVIDER_ID: prepared.settings.provider,
        },
    )
    add_span_event(inference_span, SpanEvents.LLM_INFERENCE_STARTED)
    return inference_span


def end_inference_span(run: AgentRun[ProjectorT]) -> None:
    """Emit completion and end the inference span when it is still recording."""
    if not run.inference_span.is_recording():
        return
    add_span_event(run.inference_span, SpanEvents.LLM_INFERENCE_COMPLETED)
    run.inference_span.end()


async def create_agent_run(
    prepared: PreparedRun,
    projector: ProjectorT,
    accumulator: TurnAccumulator,
) -> AgentRun[ProjectorT]:
    """Create the agent, inference span, and in-flight run handle.

    Raises:
        Exception: Domain errors from inference, knowledge, MCP, or output settings
            when agent construction cannot complete; translated at the HTTP boundary.

    """
    agent = await AgentFactory.create_agent(prepared.settings)
    return AgentRun(
        agent=agent,
        projector=projector,
        accumulator=accumulator,
        inference_span=start_inference_span(prepared),
        inference_start_time=time.monotonic(),
    )
