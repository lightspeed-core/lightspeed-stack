"""Faiss vector store backed by a sqlite-faiss kvstore file."""

import asyncio
import base64
import io
import json
import os
import sqlite3
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final, Literal, Optional, Self, cast

# Docling and sentence-transformers load torch's libomp. faiss-cpu ships
# another copy, and the second runtime aborts the process on the first search.
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

# pylint: disable=wrong-import-position
import faiss
import numpy as np
from pydantic_ai.embeddings import Embedder, EmbeddingSettings

from knowledge.errors import DynamicStoreExistsError, VectorStoreReadOnlyError
from knowledge.names import dynamic_source_name
from knowledge.sources.base import VectorStore, VectorStoreKnowledgeSource
from knowledge.sources.utils import embedder_for_model, retrieval_mode
from knowledge.types import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeMatch,
    KnowledgeReadiness,
    VectorStoreDetails,
)
from models.config import RagConfiguration, RagStore

# pylint: enable=wrong-import-position

_KV_NAMESPACE: Final[str] = "vector_io::faiss"
_KV_VERSION: Final[str] = "v3"


class FaissVectorStore(VectorStore):  # pylint: disable=too-many-instance-attributes
    """One FAISS index inside a sqlite-faiss file.

    The file can hold many vector ids. This instance reads and, when
    ``writable`` is set, writes only ``vector_store_id``. The row key is
    ``vector_io::faiss:faiss_index:v3::<vector_store_id>``. BYOK stores leave
    ``writable`` false and refuse ``add_document``.
    """

    def __init__(
        self,
        db_path: str | Path,
        vector_store_id: str,
        *,
        embedder: Optional[Embedder] = None,
        embedding_settings: Optional[EmbeddingSettings] = None,
        writable: bool = False,
    ) -> None:
        """Load one store's Faiss index and chunk map from a sqlite-faiss file.

        Args:
            db_path: Path to the sqlite-faiss kvstore file.
            vector_store_id: Store id inside the file to load.
            embedder: Embedder used when adding documents. Required for writes.
            embedding_settings: Optional settings passed to the embedder.
            writable: When true, ``add_document`` and ``remove_document``
                update this id's index. BYOK stores stay read-only.

        Raises:
            KeyError: If `vector_store_id` isn't present in `db_path`.

        """
        self._db_path = str(db_path)
        self._vector_store_id = vector_store_id
        self._embedder = embedder
        self._embedding_settings = embedding_settings
        self._writable = writable
        self._lock = asyncio.Lock()
        loaded = _load_store(self._db_path, vector_store_id)
        self._index, self._chunks, self._documents, self._record = loaded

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
        if not embeddings or self._index.ntotal == 0:
            return []
        queries = np.ascontiguousarray(np.asarray(embeddings, dtype=np.float32))
        # Faiss aborts when k is greater than the number of stored vectors.
        neighbor_count = min(limit, int(self._index.ntotal))
        # Search on this thread. A worker thread initializes faiss's second
        # copy of libomp and aborts once torch has been imported.
        distances, indices = self._index.search(queries, neighbor_count)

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
                    content=chunk.content,
                    score=score,
                    id=chunk.id,
                    source=chunk.source,
                    metadata=chunk.metadata,
                )
            )
        return matches

    async def add_document(self, document: KnowledgeDocument) -> None:
        """Chunk and embed ``document``, then append it to this index.

        A blank document is recorded with no chunks and does not call the
        embedder. A failure while persisting restores the previous index.

        Args:
            document: Document text to store under this vector id.

        Raises:
            VectorStoreReadOnlyError: This store was opened read-only, or it
                has no embedder.

        """
        embedder = self._require_writable()
        # Imported here so reading a static index does not load Docling.
        from knowledge.processing.chunking import (  # pylint: disable=import-outside-toplevel
            chunk_document,
        )
        from knowledge.processing.embedding import (  # pylint: disable=import-outside-toplevel
            embed_chunks,
        )

        chunks = await asyncio.to_thread(chunk_document, document)
        stamped = [
            _stamp_chunk(chunk, document, self._vector_store_id) for chunk in chunks
        ]
        embeddings = await embed_chunks(
            stamped,
            embedder,
            settings=self._embedding_settings,
        )
        async with self._lock:
            previous = _snapshot(self)
            try:
                if stamped:
                    _append_chunks(self, stamped, embeddings)
                self._documents[document.id] = [chunk.id for chunk in stamped]
                self._record.usage_bytes = _usage_bytes(self._chunks)
                self._record.last_active_at = int(time.time())
                async with _file_lock(self._db_path):
                    _persist_faiss_store(self)
            except Exception:
                _restore(self, previous)
                raise

    async def remove_document(self, document_id: str) -> bool:
        """Delete every chunk for ``document_id`` from this index.

        Args:
            document_id: Document id passed to ``add_document``.

        Returns:
            True when the document was recorded. False when it was not.

        Raises:
            VectorStoreReadOnlyError: This store was opened read-only.

        """
        self._require_writable()
        async with self._lock:
            chunk_ids = self._documents.get(document_id)
            if chunk_ids is None:
                return False
            previous = _snapshot(self)
            try:
                _drop_chunk_ids(self, set(chunk_ids))
                self._documents.pop(document_id, None)
                self._record.usage_bytes = _usage_bytes(self._chunks)
                self._record.last_active_at = int(time.time())
                async with _file_lock(self._db_path):
                    _persist_faiss_store(self)
            except Exception:
                _restore(self, previous)
                raise
        return True

    def document_ids(self) -> list[str]:
        """Return document ids recorded on this vector id."""
        return list(self._documents)

    @property
    def metadata(self) -> dict[str, Any]:
        """Return a copy of the metadata stored beside this index."""
        return dict(self._record.metadata)

    def details(self) -> VectorStoreDetails:
        """Return the record stored beside this index."""
        record = self._record
        return VectorStoreDetails(
            id=record.id,
            name=record.name,
            created_at=record.created_at,
            last_active_at=record.last_active_at,
            expires_at=record.expires_at,
            usage_bytes=record.usage_bytes,
            metadata=dict(record.metadata),
        )

    async def update_details(
        self,
        *,
        expires_at: Optional[int] = None,
        metadata: Optional[dict[str, Any]] = None,
        update_expires: bool = False,
    ) -> VectorStoreDetails:
        """Update expiry or metadata without rebuilding the index.

        Args:
            expires_at: New expiry timestamp. Used when ``update_expires``
                is true.
            metadata: Metadata that replaces the stored dictionary.
            update_expires: When true, store ``expires_at`` even if it is
                None.

        Returns:
            The record after the update.

        Raises:
            VectorStoreReadOnlyError: This store was opened read-only.

        """
        self._require_writable()
        async with self._lock:
            if update_expires:
                self._record.expires_at = expires_at
            if metadata is not None:
                self._record.metadata = dict(metadata)
            self._record.last_active_at = int(time.time())
            async with _file_lock(self._db_path):
                _persist_faiss_store(self)
        return self.details()

    def delete_index(self) -> None:
        """Remove this vector id's index. The sqlite file stays.

        Raises:
            VectorStoreReadOnlyError: This store was opened read-only.

        """
        self._require_writable()
        _delete_index(self._db_path, self._vector_store_id)

    async def rename(self, vector_store_id: str, name: str) -> None:
        """Move this index to another vector id without re-embedding.

        Args:
            vector_store_id: New id. Becomes this store's kvstore key.
            name: Display name stored with the index.

        Raises:
            VectorStoreReadOnlyError: This store was opened read-only.
            DynamicStoreExistsError: ``vector_store_id`` already has an index.

        """
        self._require_writable()
        if vector_store_id != self._vector_store_id and _index_exists(
            self._db_path, vector_store_id
        ):
            raise DynamicStoreExistsError(vector_store_id)
        async with self._lock:
            previous_id = self._vector_store_id
            self._vector_store_id = vector_store_id
            self._record.id = vector_store_id
            self._record.name = name
            self._record.last_active_at = int(time.time())
            self._chunks = {
                row: _retarget_chunk(chunk, vector_store_id)
                for row, chunk in self._chunks.items()
            }
            async with _file_lock(self._db_path):
                _persist_faiss_store(self)
                if vector_store_id != previous_id:
                    _delete_index(self._db_path, previous_id)

    @classmethod
    def create(  # pylint: disable=too-many-arguments
        cls,
        db_path: str | Path,
        vector_store_id: str,
        *,
        dimension: int,
        name: str,
        embedder: Embedder,
        embedding_settings: Optional[EmbeddingSettings] = None,
        metadata: Optional[dict[str, Any]] = None,
        expires_at: Optional[int] = None,
    ) -> Self:
        """Create an empty index for ``vector_store_id`` in ``db_path``.

        Args:
            db_path: Sqlite file shared by every runtime vector id.
            vector_store_id: Id of the new index.
            dimension: Width of the empty ``IndexFlatL2``.
            name: Display name stored with the index.
            embedder: Embedder used by later ``add_document`` calls.
            embedding_settings: Optional settings passed to the embedder.
            metadata: Metadata stored with the index.
            expires_at: Optional expiry timestamp. It is stored and not swept.

        Returns:
            A writable store for the new id.

        Raises:
            DynamicStoreExistsError: That vector id already has an index.

        """
        path = str(db_path)
        _ensure_kvstore(path)
        now = int(time.time())
        record = _FaissRecord(
            id=vector_store_id,
            name=name,
            created_at=now,
            last_active_at=now,
            expires_at=expires_at,
            metadata=dict(metadata or {}),
        )
        _insert_empty_index(path, vector_store_id, dimension, record)
        return cls(
            path,
            vector_store_id,
            embedder=embedder,
            embedding_settings=embedding_settings,
            writable=True,
        )

    def _require_writable(self) -> Embedder:
        """Return the embedder when this store accepts document writes.

        Raises:
            VectorStoreReadOnlyError: The store is read-only or has no embedder.

        """
        if not self._writable or self._embedder is None:
            raise VectorStoreReadOnlyError(self._vector_store_id)
        return self._embedder


def faiss_kv_key(vector_store_id: str) -> str:
    """Build the sqlite-faiss kvstore key for `vector_store_id`."""
    return f"{_KV_NAMESPACE}:faiss_index:{_KV_VERSION}::{vector_store_id}"


def deserialize_index(payload: str) -> faiss.Index:
    """Decode a sqlite-faiss-stored Faiss index blob (base64 of an .npy uint8 array)."""
    raw = base64.b64decode(payload)
    arr = np.load(io.BytesIO(raw), allow_pickle=False)
    return faiss.deserialize_index(np.ascontiguousarray(arr, dtype=np.uint8))


def serialize_index(index: faiss.Index) -> str:
    """Encode a Faiss index as the sqlite-faiss blob `deserialize_index` reads.

    Args:
        index: In-memory Faiss index.

    Returns:
        Base64 text of an ``.npy`` uint8 array produced by ``faiss.serialize_index``.

    """
    array = np.ascontiguousarray(faiss.serialize_index(index), dtype=np.uint8)
    buffer = io.BytesIO()
    np.save(buffer, array)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _chunk_from_stored(chunk_data: dict[str, Any]) -> KnowledgeChunk:
    """Map a sqlite-faiss ``chunk_by_index`` payload onto a :class:`KnowledgeChunk`."""
    metadata = chunk_data.get("metadata") or {}
    stored_id = chunk_data.get("chunk_id")
    source = chunk_data["source"] if "source" in chunk_data else stored_id
    return KnowledgeChunk(
        content=chunk_data["content"],
        source=source,
        metadata=metadata,
        id=stored_id or str(uuid.uuid4()),
    )


def _load_store(
    db_path: str, vector_store_id: str
) -> tuple[
    faiss.Index, dict[int, KnowledgeChunk], dict[str, list[str]], "_FaissRecord"
]:
    """Read one vector id's index, chunks, document map, and record."""
    connection = sqlite3.connect(db_path)
    try:
        row = connection.execute(
            "SELECT value FROM kvstore WHERE key = ?",
            (faiss_kv_key(vector_store_id),),
        ).fetchone()
    finally:
        connection.close()

    if row is None:
        raise KeyError(
            f"No FAISS index found for vector_store_id={vector_store_id!r} in {db_path!r}"
        )

    payload = json.loads(row[0])
    index = deserialize_index(payload["faiss_index"])

    chunks: dict[int, KnowledgeChunk] = {}
    for idx_str, chunk_json in payload["chunk_by_index"].items():
        chunks[int(idx_str)] = _chunk_from_stored(json.loads(chunk_json))
    documents = {
        str(document_id): [str(chunk_id) for chunk_id in chunk_ids]
        for document_id, chunk_ids in payload.get("documents", {}).items()
    }
    record = _record_from_payload(payload, vector_store_id)
    record.usage_bytes = _usage_bytes(chunks)
    return index, chunks, documents, record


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
        writable: bool = False,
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
            writable: When true, ``add_document`` updates this vector id.

        """
        index_store = FaissVectorStore(
            db_path,
            vector_store_id,
            embedder=embedder,
            embedding_settings=embedding_settings,
            writable=writable,
        )
        self._index_store = index_store
        super().__init__(
            name=name,
            store=index_store,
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

    def document_ids(self) -> list[str]:
        """Return document ids recorded on this source's vector id."""
        return self._index_store.document_ids()

    @property
    def metadata(self) -> dict[str, Any]:
        """Return metadata stored with this source's index."""
        return self._index_store.metadata

    async def details(self) -> VectorStoreDetails:
        """Return the record stored beside this source's index."""
        return self._index_store.details()

    async def update_details(
        self,
        *,
        expires_at: Optional[int] = None,
        metadata: Optional[dict[str, Any]] = None,
        update_expires: bool = False,
    ) -> VectorStoreDetails:
        """Update expiry or metadata without rebuilding the index.

        Args:
            expires_at: New expiry timestamp. Used when ``update_expires``
                is true.
            metadata: Metadata that replaces the stored dictionary.
            update_expires: When true, store ``expires_at`` even if it is
                None.

        Returns:
            The record after the update.

        """
        return await self._index_store.update_details(
            expires_at=expires_at,
            metadata=metadata,
            update_expires=update_expires,
        )

    async def delete_store(self) -> None:
        """Remove this source's index. The sqlite file stays."""
        self._index_store.delete_index()

    async def rename(self, store_name: str) -> None:
        """Rename this source to ``dynamic-<store_name>`` without re-embedding.

        Args:
            store_name: New name. The vector id becomes ``dynamic-`` plus
                that name.

        """
        vector_store_id = dynamic_source_name(store_name)
        await self._index_store.rename(vector_store_id, store_name)
        self.name = vector_store_id

    @classmethod
    def create(  # pylint: disable=too-many-arguments
        cls,
        db_path: str | Path,
        store_name: str,
        *,
        dimension: int,
        embedder: Embedder,
        embedding_settings: Optional[EmbeddingSettings] = None,
        max_matches: int = 5,
        score_threshold: float = 0.0,
        score_multiplier: float = 1.0,
        metadata: Optional[dict[str, Any]] = None,
        expires_at: Optional[int] = None,
    ) -> Self:
        """Create an empty runtime store named ``dynamic-<store_name>``.

        Args:
            db_path: Sqlite file shared by every runtime vector id.
            store_name: Name from the vector-store create request.
            dimension: Width of the empty FAISS index.
            embedder: Embedder used to ingest documents and embed queries.
            embedding_settings: Optional settings passed to the embedder.
            max_matches: Maximum number of matches to return.
            score_threshold: Minimum raw similarity score to return.
            score_multiplier: Weight applied after merged matches are ranked.
            metadata: Metadata stored with the index.
            expires_at: Optional expiry timestamp. It is stored and not swept.

        Returns:
            A writable source whose name is ``dynamic-<store_name>``.

        Raises:
            DynamicStoreExistsError: That source name already has an index.

        """
        vector_store_id = dynamic_source_name(store_name)
        FaissVectorStore.create(
            db_path,
            vector_store_id,
            dimension=dimension,
            name=store_name,
            embedder=embedder,
            embedding_settings=embedding_settings,
            metadata=metadata,
            expires_at=expires_at,
        )
        return cls(
            name=vector_store_id,
            db_path=db_path,
            vector_store_id=vector_store_id,
            embedder=embedder,
            embedding_settings=embedding_settings,
            max_matches=max_matches,
            score_threshold=score_threshold,
            score_multiplier=score_multiplier,
            mode={"tool"},
            writable=True,
        )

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


def list_faiss_vector_store_ids(db_path: str | Path) -> list[str]:
    """Return every vector id that has an index in ``db_path``.

    Args:
        db_path: Sqlite-faiss file. A missing file has no ids.

    Returns:
        Vector ids in kvstore order. Each id has one index.

    """
    path = Path(db_path)
    if not path.exists():
        return []
    connection = sqlite3.connect(path)
    try:
        rows = connection.execute("SELECT key FROM kvstore").fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        connection.close()
    prefix = faiss_kv_key("")
    return [key.rsplit("::", 1)[-1] for (key,) in rows if str(key).startswith(prefix)]


@dataclass
class _FaissRecord:
    """Name, expiry, and metadata stored in one index payload."""

    id: str
    name: str
    created_at: int
    last_active_at: Optional[int] = None
    expires_at: Optional[int] = None
    metadata: dict[str, Any] = field(default_factory=dict)
    usage_bytes: int = 0


@dataclass
class _Snapshot:
    """Copy of one index taken before a write, used to roll the write back."""

    index: faiss.Index
    chunks: dict[int, KnowledgeChunk]
    documents: dict[str, list[str]]
    usage_bytes: int


_FILE_LOCKS: dict[str, asyncio.Lock] = {}


def _file_lock(db_path: str) -> asyncio.Lock:
    """Return the lock that serializes writes to one sqlite file."""
    lock = _FILE_LOCKS.get(db_path)
    if lock is None:
        lock = asyncio.Lock()
        _FILE_LOCKS[db_path] = lock
    return lock


def _ensure_kvstore(db_path: str) -> None:
    """Create the sqlite file and kvstore table when they are missing."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS kvstore (key TEXT PRIMARY KEY, value TEXT)"
        )
        connection.commit()
    finally:
        connection.close()


def _index_exists(db_path: str, vector_store_id: str) -> bool:
    """Return whether ``vector_store_id`` already has an index row."""
    connection = sqlite3.connect(db_path)
    try:
        row = connection.execute(
            "SELECT 1 FROM kvstore WHERE key = ?",
            (faiss_kv_key(vector_store_id),),
        ).fetchone()
    finally:
        connection.close()
    return row is not None


def _insert_empty_index(
    db_path: str,
    vector_store_id: str,
    dimension: int,
    record: _FaissRecord,
) -> None:
    """Insert one empty index row, or raise when that id already exists."""
    payload = _payload(faiss.IndexFlatL2(dimension), {}, {}, record)
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute(
            "SELECT 1 FROM kvstore WHERE key = ?",
            (faiss_kv_key(vector_store_id),),
        ).fetchone()
        if existing is not None:
            raise DynamicStoreExistsError(vector_store_id)
        connection.execute(
            "INSERT INTO kvstore (key, value) VALUES (?, ?)",
            (faiss_kv_key(vector_store_id), payload),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _persist_faiss_store(store: FaissVectorStore) -> None:
    """Write one store's index, chunks, and record in a single transaction."""
    payload = _payload(
        store._index,  # pylint: disable=protected-access
        store._chunks,  # pylint: disable=protected-access
        store._documents,  # pylint: disable=protected-access
        store._record,  # pylint: disable=protected-access
    )
    vector_store_id = store._vector_store_id  # pylint: disable=protected-access
    connection = sqlite3.connect(store._db_path)  # pylint: disable=protected-access
    try:
        connection.execute(
            "INSERT INTO kvstore (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (faiss_kv_key(vector_store_id), payload),
        )
        connection.commit()
    finally:
        connection.close()


def _delete_index(db_path: str, vector_store_id: str) -> None:
    """Remove one vector id's index row. The sqlite file stays."""
    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "DELETE FROM kvstore WHERE key = ?",
            (faiss_kv_key(vector_store_id),),
        )
        connection.commit()
    finally:
        connection.close()


def _payload(
    index: faiss.Index,
    chunks: dict[int, KnowledgeChunk],
    documents: dict[str, list[str]],
    record: _FaissRecord,
) -> str:
    """Encode one vector id's index and the chunks that belong to it."""
    return json.dumps(
        {
            "faiss_index": serialize_index(index),
            "chunk_by_index": {
                str(row): json.dumps(
                    {
                        "content": chunk.content,
                        "chunk_id": chunk.id,
                        "source": chunk.source,
                        "metadata": dict(chunk.metadata),
                    }
                )
                for row, chunk in chunks.items()
            },
            "documents": documents,
            "id": record.id,
            "name": record.name,
            "created_at": record.created_at,
            "last_active_at": record.last_active_at,
            "expires_at": record.expires_at,
            "metadata": record.metadata,
            "usage_bytes": record.usage_bytes,
        }
    )


def _record_from_payload(payload: dict[str, Any], vector_store_id: str) -> _FaissRecord:
    """Read the record stored in an index payload, with static-file defaults."""
    name = payload.get("name") or vector_store_id
    created_at = payload.get("created_at")
    return _FaissRecord(
        id=str(payload.get("id") or vector_store_id),
        name=str(name),
        created_at=int(created_at) if created_at is not None else int(time.time()),
        last_active_at=payload.get("last_active_at"),
        expires_at=payload.get("expires_at"),
        metadata=dict(payload.get("metadata") or {}),
        usage_bytes=int(payload.get("usage_bytes") or 0),
    )


def _stamp_chunk(
    chunk: KnowledgeChunk, document: KnowledgeDocument, store_id: str
) -> KnowledgeChunk:
    """Copy ``chunk`` with document and store metadata."""
    metadata = dict(chunk.metadata)
    metadata["document_id"] = document.id
    metadata["vector_store_id"] = store_id
    return replace(chunk, source=document.url, metadata=metadata)


def _retarget_chunk(chunk: KnowledgeChunk, store_id: str) -> KnowledgeChunk:
    """Point chunk metadata at a renamed store."""
    metadata = dict(chunk.metadata)
    metadata["vector_store_id"] = store_id
    return replace(chunk, metadata=metadata)


def _usage_bytes(chunks: dict[int, KnowledgeChunk]) -> int:
    """Return the UTF-8 size of every chunk."""
    return sum(len(chunk.content.encode("utf-8")) for chunk in chunks.values())


def _append_chunks(
    store: FaissVectorStore,
    chunks: list[KnowledgeChunk],
    embeddings: list[list[float] | np.ndarray],
) -> None:
    """Append vectors to the live index and remember their chunks."""
    if not chunks:
        return
    vectors = np.asarray(embeddings, dtype=np.float32)
    start = int(store._index.ntotal)  # pylint: disable=protected-access
    store._index.add(vectors)  # pylint: disable=protected-access
    for offset, chunk in enumerate(chunks):
        store._chunks[start + offset] = chunk  # pylint: disable=protected-access


def _drop_chunk_ids(store: FaissVectorStore, chunk_ids: set[str]) -> None:
    """Rebuild the index without the given chunk ids."""
    if not chunk_ids:
        return
    index = store._index  # pylint: disable=protected-access
    chunks = store._chunks  # pylint: disable=protected-access
    drop_rows = {row for row, chunk in chunks.items() if chunk.id in chunk_ids}
    kept: list[KnowledgeChunk] = []
    vectors: list[np.ndarray] = []
    for row in range(int(index.ntotal)):
        if row in drop_rows or row not in chunks:
            continue
        kept.append(chunks[row])
        vectors.append(
            cast(
                np.ndarray,
                index.reconstruct(int(row)),  # pylint: disable=no-value-for-parameter
            )
        )
    rebuilt = faiss.IndexFlatL2(int(index.d))
    if vectors:
        rebuilt.add(  # pylint: disable=no-value-for-parameter
            np.asarray(vectors, dtype=np.float32)
        )
    store._index = rebuilt  # pylint: disable=protected-access
    store._chunks = dict(enumerate(kept))  # pylint: disable=protected-access


def _snapshot(store: FaissVectorStore) -> _Snapshot:
    """Copy the live index so a failed write can be undone."""
    return _Snapshot(
        index=faiss.clone_index(store._index),  # pylint: disable=protected-access
        chunks=dict(store._chunks),  # pylint: disable=protected-access
        documents={
            key: list(value)
            for key, value in store._documents.items()  # pylint: disable=protected-access
        },
        usage_bytes=store._record.usage_bytes,  # pylint: disable=protected-access
    )


def _restore(store: FaissVectorStore, snapshot: _Snapshot) -> None:
    """Put a store back to ``snapshot`` after a failed write."""
    store._index = snapshot.index  # pylint: disable=protected-access
    store._chunks = snapshot.chunks  # pylint: disable=protected-access
    store._documents = snapshot.documents  # pylint: disable=protected-access
    store._record.usage_bytes = snapshot.usage_bytes  # pylint: disable=protected-access
