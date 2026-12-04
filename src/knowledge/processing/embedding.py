"""Embed :class:`~knowledge.types.KnowledgeChunk` text with a pydantic-ai embedder."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from pydantic_ai.embeddings import Embedder, EmbeddingSettings

from knowledge.types import KnowledgeChunk


async def embed_chunk(
    chunk: KnowledgeChunk,
    embedder: Embedder,
    *,
    settings: Optional[EmbeddingSettings] = None,
) -> Sequence[float]:
    """Embed one chunk as a document.

    Args:
        chunk: Chunk whose content should be embedded.
        embedder: Embedder used for document embeddings.
        settings: Optional per-call embedding settings.

    Returns:
        The embedding vector for ``chunk``.

    """
    result = await embedder.embed_documents(chunk.content, settings=settings)
    return result.embeddings[0]


async def embed_chunks(
    chunks: Sequence[KnowledgeChunk],
    embedder: Embedder,
    *,
    settings: Optional[EmbeddingSettings] = None,
) -> list[Sequence[float]]:
    """Embed many chunks in one :meth:`Embedder.embed_documents` call.

    Args:
        chunks: Chunks whose content should be embedded, in order.
        embedder: Embedder used for document embeddings.
        settings: Optional per-call embedding settings.

    Returns:
        One embedding vector per chunk, in the same order. Empty when
        ``chunks`` is empty. The model is not called in that case.

    """
    if not chunks:
        return []
    result = await embedder.embed_documents(
        [chunk.content for chunk in chunks],
        settings=settings,
    )
    return [list(vector) for vector in result.embeddings]
