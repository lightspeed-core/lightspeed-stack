"""Prepared request and in-flight agent run handles."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional, TypedDict, TypeVar

from opentelemetry import trace
from pydantic_ai import Agent, CancellationToken
from pydantic_ai.messages import ModelMessage
from pydantic_ai.tools import DeferredToolResults
from pydantic_ai.usage import UsageLimits

from agent.execution.accumulator import TurnAccumulator
from agent.execution.projector import AgentEventProjector
from agent.types.settings import AgentSettings
from authentication.interface import AuthTuple
from conversations.agent_history.models import ResolvedAgentRun
from models.common.agents import AgentRunDeps

ProjectorT = TypeVar("ProjectorT", bound=AgentEventProjector)


class AgentStreamKwargs(TypedDict, total=False):
    """Keyword arguments forwarded to Agent.run_stream_events.

    Attributes:
        message_history: Prior model messages for the conversation.
        deferred_tool_results: Tool results resumed after a deferred call.
        conversation_id: Conversation identifier, when one exists.
        run_id: Agent run identifier.
        deps: Per-run collector passed into the agent.
        usage_limits: Optional pydantic-ai usage limits.
        instructions: Extra instructions for this run.
        cancellation_token: When set, allows external cancellation of the run.

    """

    message_history: list[ModelMessage]
    deferred_tool_results: Optional[DeferredToolResults]
    conversation_id: Optional[str]
    run_id: Optional[str]
    deps: AgentRunDeps
    usage_limits: Optional[UsageLimits]
    instructions: Optional[str]
    cancellation_token: Optional[CancellationToken]


@dataclass(kw_only=True)
class PreparedRun:  # pylint: disable=too-many-instance-attributes
    """Prepared request state for an agent run.

    Attributes:
        settings: Agent capabilities and model configuration.
        resolved: Conversation id, run id, and persisted message history.
        auth: Authenticated user tuple from the HTTP layer.
        generate_topic_summary: Whether finalize may title a new conversation.
        started_at: UTC timestamp when prepare began.
        endpoint_path: Metrics and telemetry path label.
        root_span: OpenTelemetry span for the HTTP request.
        available_quotas: Quota snapshot updated during or after the agent run.

    """

    settings: AgentSettings
    resolved: ResolvedAgentRun
    auth: AuthTuple
    generate_topic_summary: bool
    started_at: datetime
    endpoint_path: str
    root_span: trace.Span
    available_quotas: dict[str, int] = field(default_factory=dict)


@dataclass
class AgentRun[ProjectorT]:
    """In-flight agent run shared by streaming and non-streaming handlers.

    Attributes:
        agent: Configured pydantic-ai agent for this request.
        projector: Product projector over the native event stream.
        accumulator: Turn facts filled by observe and read at persist.
        inference_span: Child span covering model inference.
        inference_start_time: Monotonic time when inference started.

    """

    agent: Agent[AgentRunDeps, Any]
    projector: ProjectorT
    accumulator: TurnAccumulator
    inference_span: trace.Span
    inference_start_time: float
