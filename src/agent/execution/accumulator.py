"""Per-turn mutable state filled during observe and read at persist."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional, Self

from conversations.display_history.agentic.projection import AgentRunOutcome
from models.common.agents import AgentRunDeps
from models.common.turn_summary import TurnSummary

if TYPE_CHECKING:
    from agent.execution.prepared import PreparedRun


@dataclass(kw_only=True)
class TurnAccumulator:
    """Per-turn mutable state filled during observe and read at persist.

    Attributes:
        run_id: Agent run identifier used on the persisted turn.
        request_id: Client-facing request identifier.
        conversation_id: Conversation the turn belongs to, when one exists.
        deps: Per-run collector passed into the agent.
        turn_summary: Query-shaped turn built from the completed agent run.
        outcome: Completed or cancelled agent run, when the stream finished.
        error: Failure from the native stream, persist, or a later step.

    """

    run_id: str
    request_id: str
    conversation_id: Optional[str]
    deps: AgentRunDeps = field(default_factory=AgentRunDeps)
    turn_summary: TurnSummary = field(default_factory=TurnSummary)
    outcome: Optional[AgentRunOutcome] = None
    error: Optional[Exception] = None

    @classmethod
    def from_prepared(cls, prepared: PreparedRun) -> Self:
        """Create turn state with ids taken from the prepared request."""
        return cls(
            run_id=prepared.resolved.run_id,
            request_id=prepared.resolved.run_id,
            conversation_id=prepared.resolved.conversation_id,
        )
