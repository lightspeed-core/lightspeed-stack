"""Per-run fields collected during an agent run for projection."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from models.common.turn_summary import ContextStatus, RAGChunk, ReferencedDocument

type AgentRunContextStatus = Literal["full", "compacted"]
"""Whether agent history for this run was compacted."""


class AgentRunDeps(BaseModel):
    """Mutable collector capabilities fill during one agent run.

    The caller passes one instance into the run. Capabilities update it in
    place; projection reads the same object afterward.

    Attributes:
        context_status: Whether agent history was full or compacted.
        referenced_documents: Citations from knowledge search, both automatic
            inline retrieval and the search tool.
        rag_chunks: RAG chunks from knowledge search, both automatic inline
            retrieval and the search tool.

    """

    model_config = ConfigDict(extra="forbid")

    context_status: AgentRunContextStatus = Field(
        default="full",
        description="Whether agent history for this run was full or compacted",
    )
    referenced_documents: list[ReferencedDocument] = Field(
        default_factory=list,
        description=(
            "Citations from knowledge search, both automatic inline retrieval "
            "and the search tool"
        ),
    )
    rag_chunks: list[RAGChunk] = Field(
        default_factory=list,
        description=(
            "RAG chunks from knowledge search, both automatic inline retrieval "
            "and the search tool"
        ),
    )


def public_context_status(
    pre_agent: ContextStatus, run: AgentRunContextStatus
) -> AgentRunContextStatus:
    """Combine pre-agent and in-run compaction for the query wire field.

    Args:
        pre_agent: Status reported by pre-agent conversation compaction.
        run: Status recorded on the agent run after inference.

    Returns:
        full when neither path compacted history; compacted when either did.

    """
    if pre_agent == "summarized" or run == "compacted":
        return "compacted"
    return "full"
