"""Faiss vector store backed by a sqlite-faiss kvstore file."""

import asyncio
import base64
import io
import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any, Final, Literal, Optional, Self

import faiss
import numpy as np
from pydantic_ai.embeddings import Embedder, EmbeddingSettings

from knowledge.sources.base import VectorStore, VectorStoreKnowledgeSource
from knowledge.sources.utils import embedder_for_model, retrieval_mode
from knowledge.types import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeMatch,
    KnowledgeReadiness,
)
from models.config import RagConfiguration, RagStore

_KV_NAMESPACE: Final[str] = "vector_io::faiss"
_KV_VERSION: Final[str] = "v3"


class FaissVectorStore(VectorStore):  # pylint: disable=too-few-public-methods
    """Vector store backed by a local sqlite-faiss BYOK database file.

    Reads the sqlite-faiss kvstore layout that ``rag-content`` writes: a
    SQLite ``kvstore`` table keyed by
    ``vector_io::faiss:faiss_index:v3::<vector_store_id>``, whose value is a
    JSON blob holding a base64-encoded, serialized `faiss.Index` plus a
    ``chunk_by_index`` map from Faiss row id to chunk text/metadata, loaded as
    :class:`KnowledgeChunk`. The
    database is read-only at search time, so the index and chunk map are
    loaded once, eagerly, in the constructor.

    A single file can hold more than one vector store; `vector_store_id`
    picks which one this instance serves.
    """

    def __init__(self, db_path: str | Path, vector_store_id: str) -> None:
        """Load one store's Faiss index and chunk map from a sqlite-faiss file.

        Args:
            db_path: Path to the sqlite-faiss kvstore file.
            vector_store_id: Store id inside the file to load.

        Raises:
            KeyError: If `vector_store_id` isn't present in `db_path`.

        """
        self._db_path = str(db_path)
        self._vector_store_id = vector_store_id
        self._index, self._chunks = _load_store(self._db_path, vector_store_id)

    async def search(  # pylint: disable=too-many-locals
        self,
        embeddings: list[list[float]],
        source_name: str,
        limit: int = 5,
        threshold: float = 0.0,
    ) -> list[KnowledgeMatch]:
        """Search the vector store for matches.

        `embeddings` may contain more than one query vector (e.g. one per
        chunk of a multi-part query); matches for each are merged, deduped by
        index row (keeping the best score per row), and ranked together
        before being truncated to `limit`. Faiss L2 distances are converted
        to a bounded, higher-is-better score via ``1 / (1 + distance)``;
        rows scoring below `threshold` are dropped.
        """
        queries = np.asarray(embeddings, dtype=np.float32)
        # Faiss is a blocking C++ call; run it off the event loop thread.
        distances, indices = await asyncio.to_thread(self._index.search, queries, limit)

        best_score: dict[int, float] = {}
        for row_distances, row_indices in zip(distances, indices):
            for distance, idx in zip(row_distances, row_indices):
                if idx < 0 or idx not in self._chunks:
                    continue
                score = 1.0 / (1.0 + float(distance))
                if score < threshold:
                    continue
                if idx not in best_score or score > best_score[idx]:
                    best_score[idx] = score

        ranked = sorted(best_score.items(), key=lambda item: item[1], reverse=True)[
            :limit
        ]
        matches: list[KnowledgeMatch] = []
        for idx, score in ranked:
            chunk = self._chunks[idx]
            matches.append(
                KnowledgeMatch(
                    chunk=replace(chunk, source=source_name),
                    document=KnowledgeDocument(
                        url=None,
                        title=chunk.metadata["filename"],
                        id=chunk.metadata["document_id"],
                        source=source_name,
                    ),
                    score=score,
                )
            )
        return matches


def _kv_key(vector_store_id: str) -> str:
    """Build the sqlite-faiss kvstore key for `vector_store_id`."""
    return f"{_KV_NAMESPACE}:faiss_index:{_KV_VERSION}::{vector_store_id}"


def _deserialize_index(payload: str) -> faiss.Index:
    """Decode a sqlite-faiss-stored Faiss index blob (base64 of an .npy uint8 array)."""
    raw = base64.b64decode(payload)
    arr = np.load(io.BytesIO(raw), allow_pickle=False)
    return faiss.deserialize_index(arr)


def _chunk_from_stored(chunk_data: dict[str, Any]) -> KnowledgeChunk:
    """Map a sqlite-faiss ``chunk_by_index`` payload onto a :class:`KnowledgeChunk`."""
    metadata = chunk_data.get("metadata") or {}
    return KnowledgeChunk(
        content=chunk_data["content"],
        metadata=metadata,
        id=chunk_data["chunk_id"],
    )


def _load_store(
    db_path: str, vector_store_id: str
) -> tuple[faiss.Index, dict[int, KnowledgeChunk]]:
    """Read and deserialize a Faiss index plus its chunks from a sqlite-faiss kvstore file."""
    connection = sqlite3.connect(db_path)
    try:
        row = connection.execute(
            "SELECT value FROM kvstore WHERE key = ?",
            (_kv_key(vector_store_id),),
        ).fetchone()
    finally:
        connection.close()

    if row is None:
        raise KeyError(
            f"No FAISS index found for vector_store_id={vector_store_id!r} in {db_path!r}"
        )

    payload = json.loads(row[0])
    index = _deserialize_index(payload["faiss_index"])

    chunks: dict[int, KnowledgeChunk] = {}
    for idx_str, chunk_json in payload["chunk_by_index"].items():
        chunks[int(idx_str)] = _chunk_from_stored(json.loads(chunk_json))

    return index, chunks


class FaissKnowledgeSource(VectorStoreKnowledgeSource):
    """Knowledge source that uses Faiss for vector storage.

    Convenience wrapper around :class:`VectorStoreKnowledgeSource` that
    builds its :class:`FaissVectorStore` directly from a sqlite-faiss file,
    so callers don't need to construct the store separately.
    """

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        name: str,
        db_path: str | Path,
        vector_store_id: str,
        embedder: Embedder,
        embedding_settings: Optional[EmbeddingSettings] = None,
        max_matches: int = 5,
        score_threshold: float = 0.0,
        score_multiplier: float = 1.0,
        mode: Optional[set[Literal["tool", "auto"]]] = None,
    ) -> None:
        """Build a Faiss-backed knowledge source from a sqlite-faiss file.

        Args:
            name: Name of this knowledge source.
            db_path: Path to the sqlite-faiss kvstore file.
            vector_store_id: Store id inside `db_path` to load.
            embedder: Embedder used to embed search queries.
            embedding_settings: Optional settings to use for the embedding.
            max_matches: Maximum number of matches to return.
            score_threshold: Minimum similarity score to return.
            score_multiplier: Weight applied after merged matches are ranked.
                The cutoff uses the raw score.
            mode: How this source is exposed -- `'tool'`, `'auto'`, or both.
                Defaults to `{'tool'}`.

        """
        super().__init__(
            name=name,
            store=FaissVectorStore(db_path, vector_store_id),
            embedder=embedder,
            embedding_settings=embedding_settings,
            max_matches=max_matches,
            score_threshold=score_threshold,
            score_multiplier=score_multiplier,
            mode=mode if mode is not None else {"tool"},
        )

    async def readiness(self) -> KnowledgeReadiness:
        """Report the source ready once its Faiss index has been loaded.

        Construction loads the index eagerly and raises if it is missing, so a
        live instance has a usable store.

        Returns:
            Readiness with status ``ready``.

        """
        return KnowledgeReadiness(status="ready", message="FAISS index loaded")

    @classmethod
    def from_rag_configuration(cls, rag: RagConfiguration, store: RagStore) -> Self:
        """Build a FAISS source for one BYOK store.

        Args:
            rag: RAG configuration. Supplies retrieval mode and the BYOK
                chunk limit used as ``max_matches``.
            store: FAISS store entry to load. ``score_multiplier`` weights
                this source after merged matches are ranked; the cutoff uses
                the raw score.

        Returns:
            A source named ``store.rag_id``.

        Raises:
            ValueError: If ``store`` is not a FAISS store or ``db_path`` is
                missing.

        """
        if store.backend != "faiss":
            raise ValueError(
                f"Cannot build a FAISS knowledge source for backend {store.backend!r}"
            )
        if not store.db_path:
            raise ValueError(f"db_path is required for FAISS store {store.rag_id!r}")
        return cls(
            name=store.rag_id,
            db_path=store.db_path,
            vector_store_id=store.vector_db_id,
            embedder=embedder_for_model(store.embedding_model),
            embedding_settings={"dimensions": store.embedding_dimension},
            max_matches=rag.byok.max_chunks,
            score_threshold=store.relevance_cutoff_score,
            score_multiplier=store.score_multiplier,
            mode=retrieval_mode(rag, store.rag_id),
        )
