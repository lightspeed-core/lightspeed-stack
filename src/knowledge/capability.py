"""``Knowledge`` capability: vector-similarity search ("RAG") over knowledge sources.

Each attached :class:`~lightspeed.core.agent.knowledge.sources.base.KnowledgeSource`
declares its own `mode` -- exposed to the agent via a single model-callable
`search_knowledge` tool spanning every tool-mode source (`'tool'`), as
automatic inline context injection of the merged, ranked matches (`'auto'`), or both -- so a
single `Knowledge` capability can combine several sources, each exposed
however it needs to be. Configure sources under `knowledge.sources` in
`lightspeed-stack.yaml` (see
:class:`~lightspeed.core.agent.knowledge.factory.KnowledgeCapabilityFactory`),
or construct this directly for programmatic use, the same way
:class:`pydantic_ai_harness.memory.Memory` is used standalone.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Optional

from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import TextContent, UserContent
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.tools import RunContext
from pydantic_ai.toolsets import AgentToolset
from sentence_transformers import CrossEncoder

import constants
from knowledge.citations import record_rag_chunks, record_referenced_documents
from knowledge.search import search_sources
from knowledge.sources.base import KnowledgeSource
from knowledge.toolset import KnowledgeToolset
from knowledge.types import KnowledgeMatch
from knowledge.utils import append_latest_message, extract_latest_message_text
from models.common.agents.run_deps import AgentRunDeps


@dataclass
class Knowledge(AbstractCapability[AgentRunDeps]):
    """Vector-similarity search ("RAG") over one or more :class:`KnowledgeSource` instances."""

    sources: Sequence[KnowledgeSource]
    """Knowledge sources to search. Each source's own `mode` controls how it's exposed."""

    reranker: Optional[CrossEncoder] = None
    """Optional `sentence-transformers` cross-encoder model id (e.g.
    `'cross-encoder/ms-marco-MiniLM-L-6-v2'`) used to rerank matches by
    relevance to the query before they're returned or injected. Loaded
    lazily on first use; requires the `sentence-transformers` package."""

    auto_max_matches: int = constants.DEFAULT_INLINE_RAG_MAX_CHUNKS
    """Maximum merged matches injected for auto-mode sources.

    This is ``rag.retrieval.inline.max_chunks``: the cap after per-source
    fetch and optional reranking, not the per-store fetch size.
    """

    tool_max_matches: int = constants.DEFAULT_TOOL_RAG_MAX_CHUNKS
    """Maximum merged matches returned by the search tool.

    This is ``rag.retrieval.tool.max_chunks``.
    """

    async def before_model_request(
        self,
        ctx: RunContext[AgentRunDeps],
        request_context: ModelRequestContext,
    ) -> ModelRequestContext:
        """Search auto-mode sources, inject the ranked matches, and record them.

        Injected matches are copied onto ``AgentRunDeps.referenced_documents``
        and ``AgentRunDeps.rag_chunks``.
        """

        def to_message(matches: list[KnowledgeMatch]) -> Optional[UserContent]:
            if not matches:
                return None

            match_blocks = [
                f'<match id="{match.id}" source="{match.source}" '
                f'knowledge_source="{match.metadata.get("knowledge_source", "")}">\n'
                f"{match.content.strip()}\n"
                f"</match>"
                for match in matches
            ]

            body = "\n\n".join(match_blocks)

            return TextContent(
                content=f"<knowledge>\n{body}\n</knowledge>",
                metadata={
                    "kind": "knowledge",
                    "knowledge_scores": {match.id: match.score for match in matches},
                    "knowledge_metadata": {
                        match.id: match.metadata for match in matches
                    },
                    "knowledge_sources": {
                        match.id: match.metadata.get("knowledge_source")
                        for match in matches
                    },
                },
            )

        auto_sources = [source for source in self.sources if "auto" in source.mode]
        if not auto_sources:
            return request_context

        prompt = extract_latest_message_text(request_context.messages)
        if not prompt:
            return request_context

        matches = await search_sources(
            auto_sources,
            prompt,
            self.reranker,
            limit=self.auto_max_matches,
        )
        if message := to_message(matches):
            append_latest_message(request_context.messages, message)
            self.record_auto_matches(ctx, matches)

        return request_context

    def record_auto_matches(
        self,
        ctx: RunContext[AgentRunDeps],
        matches: list[KnowledgeMatch],
    ) -> None:
        """Copy auto-mode matches onto the run's citations and RAG chunks.

        Parameters:
            ctx: Run context whose dependencies collect citations and chunks.
            matches: Ranked matches injected into the model request.

        """
        record_referenced_documents(ctx.deps, matches)
        record_rag_chunks(ctx.deps, matches)

    def get_toolset(self) -> AgentToolset[AgentRunDeps] | None:
        """Provide a `search_knowledge` tool spanning every `'tool'`-mode source."""
        tool_sources = [source for source in self.sources if "tool" in source.mode]
        return (
            KnowledgeToolset(
                tool_sources,
                reranker=self.reranker,
                max_matches=self.tool_max_matches,
            )
            if tool_sources
            else None
        )
