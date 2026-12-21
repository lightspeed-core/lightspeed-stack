"""Unit tests for knowledge source and vector store bases."""

from dataclasses import dataclass
from typing import cast

import pytest
from pydantic_ai.embeddings import Embedder

from knowledge.errors import VectorStoreReadOnlyError
from knowledge.sources.base import (
    KnowledgeSource,
    VectorStore,
    VectorStoreKnowledgeSource,
)
from knowledge.types import KnowledgeDocument, KnowledgeMatch, KnowledgeReadiness


class _ReadOnlyStore(VectorStore):  # pylint: disable=too-few-public-methods
    """Store that keeps the base write methods."""

    async def search(
        self,
        embeddings: list[list[float]],
        limit: int = 5,
        threshold: float = 0.0,
    ) -> list[KnowledgeMatch]:
        """Return no matches."""
        del embeddings, limit, threshold
        return []


class _RecordingStore(VectorStore):
    """Store that records document writes."""

    def __init__(self) -> None:
        """Start with no recorded writes."""
        self.added: list[KnowledgeDocument] = []
        self.removed: list[str] = []

    async def search(
        self,
        embeddings: list[list[float]],
        limit: int = 5,
        threshold: float = 0.0,
    ) -> list[KnowledgeMatch]:
        """Return no matches."""
        del embeddings, limit, threshold
        return []

    async def add_document(self, document: KnowledgeDocument) -> None:
        """Record the document passed to this store."""
        self.added.append(document)

    async def remove_document(self, document_id: str) -> bool:
        """Record the id and report whether that document was stored."""
        self.removed.append(document_id)
        return document_id == "file-1"


@dataclass
class _StaticSource(KnowledgeSource):
    """Source used to check the dynamic default."""

    async def search(self, prompt: str) -> list[KnowledgeMatch]:
        """Return no matches."""
        del prompt
        return []

    async def readiness(self) -> KnowledgeReadiness:
        """Report the source ready."""
        return KnowledgeReadiness(status="ready")


@dataclass
class _VectorSource(  # pylint: disable=too-few-public-methods
    VectorStoreKnowledgeSource
):
    """Vector source with a trivial readiness check."""

    async def readiness(self) -> KnowledgeReadiness:
        """Report the source ready."""
        return KnowledgeReadiness(status="ready")


def _document() -> KnowledgeDocument:
    """Build one document for write tests.

    Returns:
        A document with a stable id, source, and metadata.

    """
    return KnowledgeDocument(
        content="body",
        source="notes.md",
        id="file-1",
        metadata={"kind": "upload"},
    )


def test_knowledge_source_is_static_by_default() -> None:
    """Sources stay static until a runtime store opts into dynamic updates."""
    assert _StaticSource(name="docs").dynamic is False


@pytest.mark.asyncio
async def test_read_only_vector_store_rejects_writes() -> None:
    """The base store refuses add and remove, and the source surfaces that."""
    store = _ReadOnlyStore()
    source = _VectorSource(
        name="docs",
        store=store,
        embedder=cast(Embedder, object()),
    )
    document = _document()

    with pytest.raises(VectorStoreReadOnlyError, match="_ReadOnlyStore") as added:
        await store.add_document(document)
    assert added.value.store == "_ReadOnlyStore"

    with pytest.raises(VectorStoreReadOnlyError, match="_ReadOnlyStore") as removed:
        await source.remove_document("file-1")
    assert removed.value.store == "_ReadOnlyStore"


@pytest.mark.asyncio
async def test_vector_source_delegates_document_writes() -> None:
    """A vector knowledge source writes through its store."""
    store = _RecordingStore()
    source = _VectorSource(
        name="docs",
        store=store,
        embedder=cast(Embedder, object()),
    )
    document = _document()

    await source.add_document(document)
    removed = await source.remove_document("file-1")
    missing = await source.remove_document("missing")

    assert store.added == [document]
    assert store.removed == ["file-1", "missing"]
    assert removed
    assert not missing
