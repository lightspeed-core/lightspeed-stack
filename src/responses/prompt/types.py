"""Shared types for building agent runs from Responses input."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from pydantic_ai.messages import (
    BinaryContent,
    DocumentUrl,
    ImageUrl,
    ModelMessage,
    TextContent,
)
from pydantic_ai.tools import DeferredToolResults

# One mapped content part for a user prompt or tool return body.
type MappedUserContent = TextContent | ImageUrl | DocumentUrl | BinaryContent

# Current user turn for an agent run: plain text or multimodal parts.
type AgentUserPrompt = str | list[MappedUserContent]


@dataclass
class ResponsesAgentRunInput:
    """Agent run arguments produced from Responses input.

    Attributes:
        prompt: Current user turn for Agent.run_stream_events, or None when the
            client continues history or resumes deferred tools only.
        message_history: Earlier turns and in-thread tool activity.
        deferred_tool_results: Client tool results when resuming a deferred call.

    """

    prompt: Optional[AgentUserPrompt] = None
    message_history: list[ModelMessage] = field(default_factory=list)
    deferred_tool_results: Optional[DeferredToolResults] = None
