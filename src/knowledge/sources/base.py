"""Abstract base for pluggable knowledge sources."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal, Optional

from pydantic_ai.embeddings import Embedder, EmbeddingSettings

from knowledge.errors import VectorStoreReadOnlyError
from knowledge.types import KnowledgeDocument, KnowledgeMatch, KnowledgeReadiness


@dataclass
class KnowledgeSource(ABC):
    """Knowledge source to search, with its own exposure mode.

    `mode` lives here (rather than on whatever capability attaches this
    source) so each source controls how *it* is exposed, independent of how
    many other sources a `Knowledge` capability combines it with.
    """

    name: str
    """Name of the knowledge source."""

    mode: set[Literal["tool", "auto"]] = field(
        default_factory=lambda: {"tool"}, kw_only=True
    )
    """
    `'tool'`: exposes a model-callable `search_<name>` tool for this source.
    `'auto'`: searches the latest user prompt automatically and injects this
    source's matches as bounded, delimited context on every model request.
    """

    score_multiplier: float = field(default=1.0, kw_only=True)
    """Weight applied to this source's scores after merged matches are ranked.

    ``search`` returns the raw score, and the cutoff uses that raw score.
    Values above 1 boost this source against the others; values below 1
    reduce it. OKP stays at 1 because its scores are not on the BYOK scale.
    """

    dynamic: bool = field(default=False, kw_only=True)
    """Whether this source is dynamic, meaning it can be updated in real-time."""

    @abstractmethod
    async def search(self, prompt: str) -> list[KnowledgeMatch]:
        """Search the knowledge source for matches."""

    @abstractmethod
    async def readiness(self) -> KnowledgeReadiness:
        """Check the readiness of the knowledge source."""


class VectorStore(ABC):
    """Vector store to search by embedding vector.

    ``add_document`` and ``remove_document`` write one store. A read-only
    store raises :class:`~knowledge.errors.VectorStoreReadOnlyError`.
    """

    @abstractmethod
    async def search(
        self,
        embeddings: list[list[float]],
        limit: int = 5,
        threshold: float = 0.0,
    ) -> list[KnowledgeMatch]:
        """Search the vector store for matches.

        Args:
            embeddings: Query embedding vectors.
            limit: The maximum number of matches to return.
            threshold: The minimum similarity score to return.

        """

    async def add_document(self, document: KnowledgeDocument) -> None:
        """Add one document to this store.

        Args:
            document: Document text to chunk, embed, and store.

        Raises:
            VectorStoreReadOnlyError: This store does not accept writes.

        """
        raise VectorStoreReadOnlyError(type(self).__name__)

    async def remove_document(self, document_id: str) -> bool:
        """Remove one document and its chunks from this store.

        Args:
            document_id: Document id passed to ``add_document``.

        Returns:
            True when the document was stored here.

        Raises:
            VectorStoreReadOnlyError: This store does not accept writes.

        """
        del document_id
        raise VectorStoreReadOnlyError(type(self).__name__)


@dataclass
class VectorStoreKnowledgeSource(KnowledgeSource):
    """Knowledge source that embeds queries and searches a :class:`VectorStore`."""

    store: VectorStore
    """Vector store to search."""

    embedder: Embedder
    """Embedder to use for the search."""

    embedding_settings: Optional[EmbeddingSettings] = None
    """Settings to use for the embedding."""

    max_matches: int = 5
    """Maximum number of matches to return."""

    score_threshold: float = 0.0
    """Minimum similarity score to return."""

    async def search(self, prompt: str) -> list[KnowledgeMatch]:
        """Search the vector store for matches.

        Hits below `score_threshold` are dropped using the raw score.
        `score_multiplier` is not applied here.
        """
        embedding_result = await self.embedder.embed_query(
            prompt, settings=self.embedding_settings
        )
        embeddings = [list(vector) for vector in embedding_result.embeddings]
        return await self.store.search(
            embeddings,
            limit=self.max_matches,
            threshold=self.score_threshold,
        )

    async def add_document(self, document: KnowledgeDocument) -> None:
        """Add one document through this source's vector store.

        Args:
            document: Document text to chunk, embed, and store.

        """
        await self.store.add_document(document)

    async def remove_document(self, document_id: str) -> bool:
        """Remove one document through this source's vector store.

        Args:
            document_id: Document id passed to ``add_document``.

        Returns:
            True when the document was stored in this source.

        """
        return await self.store.remove_document(document_id)

    @abstractmethod
    async def readiness(self) -> KnowledgeReadiness:
        """Check the readiness of the vector store."""
