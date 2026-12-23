"""Faiss vector store backed by a sqlite-faiss kvstore file."""

import asyncio
import base64
import io
import json
import sqlite3
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal, Optional, Self

import faiss
import numpy as np
from pydantic_ai.embeddings import Embedder, EmbeddingSettings

from knowledge.errors import VectorStoreReadOnlyError
from knowledge.processing.chunking import chunk_document
from knowledge.processing.embedding import embed_chunks
from knowledge.sources.base import VectorStore, VectorStoreKnowledgeSource
from knowledge.sources.utils import embedder_for_model, retrieval_mode
from knowledge.types import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeMatch,
    KnowledgeReadiness,
)
from log import get_logger
from models.config import RagConfiguration, RagStore

logger = get_logger(__name__)

_KV_NAMESPACE: Final[str] = "vector_io::faiss"
_KV_VERSION: Final[str] = "v3"


@dataclass
class _IndexState:
    """In-memory Faiss index and the chunk rows written back to sqlite."""

    index: faiss.Index
    """Deserialized Faiss index. Published copies are not mutated."""

    chunks: dict[int, KnowledgeChunk]
    """Chunk text keyed by Faiss row id."""


class FaissVectorStore(VectorStore):
    """Vector store backed by a local sqlite-faiss BYOK database file.

    Reads the sqlite-faiss kvstore layout that ``rag-content`` writes: a
    SQLite ``kvstore`` table keyed by
    ``vector_io::faiss:faiss_index:v3::<vector_store_id>``, whose value is a
    JSON blob holding a base64-encoded, serialized `faiss.Index` plus a
    ``chunk_by_index`` map from Faiss row id to chunk text/metadata, loaded as
    :class:`KnowledgeChunk`. The index and chunk map are loaded eagerly in
    the constructor. Search uses that in-memory copy.

    ``add_document`` chunks and embeds one document, appends those rows, and
    rewrites the same kvstore value. ``remove_document`` drops every chunk
    whose metadata ``document_id`` matches. The published index is replaced
    only after that write succeeds. ``add_document`` needs the embedder
    passed to the constructor.

    A single file can hold more than one vector store; `vector_store_id`
    picks which one this instance serves.
    """

    def __init__(
        self,
        db_path: str | Path,
        vector_store_id: str,
        embedder: Optional[Embedder] = None,
        embedding_settings: Optional[EmbeddingSettings] = None,
    ) -> None:
        """Load one store's Faiss index and chunk map from a sqlite-faiss file.

        Args:
            db_path: Path to the sqlite-faiss kvstore file.
            vector_store_id: Store id inside the file to load.
            embedder: Embedder used by ``add_document``. Search does not use
                it. Without one, ``add_document`` raises
                :class:`~knowledge.errors.VectorStoreReadOnlyError`.
            embedding_settings: Optional settings for document embeddings.

        Raises:
            KeyError: If `vector_store_id` isn't present in `db_path`.

        """
        self._db_path = str(db_path)
        self._vector_store_id = vector_store_id
        self._embedder = embedder
        self._embedding_settings = embedding_settings
        self._lock = asyncio.Lock()
        self._state = _load_store(self._db_path, vector_store_id)

    async def search(  # pylint: disable=too-many-locals
        self,
        embeddings: list[list[float]],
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
        # The lock keeps search off an index that add or remove is cloning.
        async with self._lock:
            state = self._state
            # Faiss is a blocking C++ call; run it off the event loop thread.
            distances, indices = await asyncio.to_thread(
                state.index.search, queries, limit
            )
            chunks = state.chunks

        best_score: dict[int, float] = {}
        for row_distances, row_indices in zip(distances, indices):
            for distance, idx in zip(row_distances, row_indices):
                if idx < 0 or idx not in chunks:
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
            chunk = chunks[idx]
            matches.append(
                KnowledgeMatch(
                    content=chunk.content,
                    score=score,
                    id=chunk.id,
                    source=chunk.source,
                    metadata=chunk.metadata,
                )
            )
        return matches

    async def add_document(self, document: KnowledgeDocument) -> None:
        """Chunk, embed, and append one document to this store.

        Blank content is left out of the index. ``chunk_document`` records
        ``document_id`` on each chunk so ``remove_document`` can find them.
        The in-memory index changes only after the sqlite row is rewritten.

        Args:
            document: Document text to chunk, embed, and store.

        Raises:
            VectorStoreReadOnlyError: This store was built without an embedder.

        """
        if self._embedder is None:
            raise VectorStoreReadOnlyError(type(self).__name__)

        chunks = await asyncio.to_thread(chunk_document, document)
        embeddings = await embed_chunks(
            chunks, self._embedder, settings=self._embedding_settings
        )
        
        async with self._lock:
            try:
                updated = await asyncio.to_thread(
                    _append_chunks, self._state, chunks, embeddings
                )
                await asyncio.to_thread(
                    _save_store, self._db_path, self._vector_store_id, updated
                )
            except Exception as exc:
                logger.warning(
                    "Failed to write FAISS store %s for document %s: %s",
                    self._vector_store_id,
                    document.id,
                    type(exc).__name__,
                )
                raise
            self._state = updated
        logger.info(
            "Added document %s to FAISS store %s (%d chunks)",
            document.id,
            self._vector_store_id,
            len(chunks),
        )

    async def remove_document(self, document_id: str) -> bool:
        """Remove every chunk stored for one document.

        A chunk matches when its metadata ``document_id`` equals
        `document_id`. Matching rows are dropped, the index is rebuilt, and
        the v3 row is rewritten. A missing document leaves the file unchanged.

        Args:
            document_id: Document id passed to ``add_document``.

        Returns:
            True when at least one chunk for that document was stored.

        """
        async with self._lock:
            drop = _rows_for_document(self._state.chunks, document_id)
            if not drop:
                return False
            try:
                updated = await asyncio.to_thread(_drop_rows, self._state, drop)
                await asyncio.to_thread(
                    _save_store, self._db_path, self._vector_store_id, updated
                )
            except Exception as exc:
                logger.warning(
                    "Failed to write FAISS store %s for document %s: %s",
                    self._vector_store_id,
                    document_id,
                    type(exc).__name__,
                )
                raise
            self._state = updated
        logger.info(
            "Removed document %s from FAISS store %s (%d chunks)",
            document_id,
            self._vector_store_id,
            len(drop),
        )
        return True


def _kv_key(vector_store_id: str) -> str:
    """Build the sqlite-faiss kvstore key for `vector_store_id`."""
    return f"{_KV_NAMESPACE}:faiss_index:{_KV_VERSION}::{vector_store_id}"


def _deserialize_index(payload: str) -> faiss.Index:
    """Decode a sqlite-faiss-stored Faiss index blob (base64 of an .npy uint8 array)."""
    raw = base64.b64decode(payload)
    arr = np.load(io.BytesIO(raw), allow_pickle=False)
    return faiss.deserialize_index(arr)


def _chunk_from_stored(chunk_data: dict[str, Any]) -> KnowledgeChunk:
    """Map a sqlite-faiss ``chunk_by_index`` payload onto a :class:`KnowledgeChunk`.

    A payload without ``source`` keeps the rag-content behavior of citing
    ``chunk_id``. A payload this store wrote has ``source`` and keeps it,
    including when that value is null.
    """
    metadata = chunk_data.get("metadata") or {}
    stored_id = chunk_data.get("chunk_id")
    if "source" in chunk_data:
        source = chunk_data["source"]
    else:
        source = stored_id
    return KnowledgeChunk(
        content=chunk_data["content"],
        source=source,
        metadata=metadata,
        id=stored_id or str(uuid.uuid4()),
    )


def _chunk_to_stored(chunk: KnowledgeChunk) -> dict[str, Any]:
    """Build a ``chunk_by_index`` object for a chunk this store added."""
    return {
        "content": chunk.content,
        "chunk_id": chunk.id,
        "source": chunk.source,
        "metadata": dict(chunk.metadata),
    }


def _rows_for_document(chunks: dict[int, KnowledgeChunk], document_id: str) -> set[int]:
    """Return Faiss row ids whose chunk metadata cites `document_id`."""
    return {
        idx
        for idx, chunk in chunks.items()
        if chunk.metadata.get("document_id") == document_id
    }


def _append_chunks(
    state: _IndexState,
    chunks: Sequence[KnowledgeChunk],
    embeddings: Sequence[Sequence[float]],
) -> _IndexState:
    """Return `state` with `chunks` and `embeddings` appended.

    The index in `state` is not mutated.

    Raises:
        ValueError: If `embeddings` is not one vector per chunk, or the
            vector width does not match the index.

    """
    matrix = np.ascontiguousarray(list(embeddings), dtype=np.float32)
    shape = tuple(int(size) for size in matrix.shape)
    if matrix.ndim != 2 or shape[0] != len(chunks):
        raise ValueError(f"Expected {len(chunks)} embedding vectors, got shape {shape}")
    width = shape[1]
    dimension = int(state.index.d)
    if width != dimension:
        raise ValueError(
            f"Embedding width {width} does not match index dimension {dimension}"
        )

    index = faiss.clone_index(state.index)
    start = int(index.ntotal)
    index.add(matrix)  # pylint: disable=no-value-for-parameter
    merged_chunks = dict(state.chunks)
    for offset, chunk in enumerate(chunks):
        merged_chunks[start + offset] = chunk
    return _IndexState(index=index, chunks=merged_chunks)


def _drop_rows(state: _IndexState, drop: set[int]) -> _IndexState:
    """Return `state` without the Faiss rows in `drop`.

    Kept rows are renumbered from zero. The index in `state` is not mutated.
    """
    total = int(state.index.ntotal)
    kept = [row for row in range(total) if row not in drop]
    index = faiss.clone_index(state.index)
    index.reset()
    if kept:
        vectors = np.vstack([state.index.reconstruct(row) for row in kept])
        index.add(  # pylint: disable=no-value-for-parameter
            np.ascontiguousarray(vectors, dtype=np.float32)
        )

    chunks: dict[int, KnowledgeChunk] = {}
    for new_row, old_row in enumerate(kept):
        chunk = state.chunks.get(old_row)
        if chunk is not None:
            chunks[new_row] = chunk
    return _IndexState(index=index, chunks=chunks)


def _serialize_index(index: faiss.Index) -> str:
    """Encode a Faiss index the way sqlite-faiss stores it."""
    buffer = io.BytesIO()
    np.save(buffer, faiss.serialize_index(index))
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _save_store(db_path: str, vector_store_id: str, state: _IndexState) -> None:
    """Rewrite one store's v3 kvstore row."""
    payload = json.dumps(
        {
            "faiss_index": _serialize_index(state.index),
            "chunk_by_index": {
                str(idx): json.dumps(_chunk_to_stored(chunk))
                for idx, chunk in state.chunks.items()
            },
        }
    )
    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "INSERT OR REPLACE INTO kvstore (key, value) VALUES (?, ?)",
            (_kv_key(vector_store_id), payload),
        )
        connection.commit()
    finally:
        connection.close()


def _load_store(db_path: str, vector_store_id: str) -> _IndexState:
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

    return _IndexState(index=index, chunks=chunks)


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
            embedder: Embedder used for search queries and ``add_document``.
            embedding_settings: Optional settings for query and document
                embeddings.
            max_matches: Maximum number of matches to return.
            score_threshold: Minimum similarity score to return.
            score_multiplier: Weight applied after merged matches are ranked.
                The cutoff uses the raw score.
            mode: How this source is exposed -- `'tool'`, `'auto'`, or both.
                Defaults to `{'tool'}`.

        """
        super().__init__(
            name=name,
            store=FaissVectorStore(
                db_path,
                vector_store_id,
                embedder=embedder,
                embedding_settings=embedding_settings,
            ),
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
