"""pgvector knowledge source that reads OGX ``remote::pgvector`` tables.

OGX release 1.2 stores each vector store in its own PostgreSQL table,
``vs_<sanitized identifier>``, created by
``ogx.providers.remote.vector_io.pgvector.PGVectorIndex``. A row holds the
chunk id, the embedded chunk as JSONB (``document``), the ``embedding``
vector, the flattened ``content_text``, and a ``tokenized_content``
tsvector. Identifiers are sanitized the same way OGX does: every character
outside ``[A-Za-z0-9_]`` becomes an underscore.

Static BYOK stores only search. They do not create the ``vector`` extension,
tables, or indexes, and they do not write rows. Similarity uses OGX's
default cosine operator (``<=>``) and ``1 / distance`` score. The service
configuration has no distance-metric setting, so other pgvector operators
are not selectable here.

Writable runtime stores share one database. Each vector id has one
``vs_<sanitized id>`` table, and search reads it with the same query as a
static store. The store record lives in that table's comment.
"""

# pylint: disable=too-many-lines

import asyncio
import json
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, Literal, Optional, Self

import asyncpg
from pydantic import SecretStr
from pydantic_ai.embeddings import Embedder, EmbeddingSettings

from knowledge.errors import DynamicStoreExistsError, VectorStoreReadOnlyError
from knowledge.names import DYNAMIC_SOURCE_PREFIX, dynamic_source_name
from knowledge.sources.base import VectorStore, VectorStoreKnowledgeSource
from knowledge.sources.utils import embedder_for_model, retrieval_mode
from knowledge.types import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeMatch,
    KnowledgeReadiness,
    VectorStoreDetails,
)
from log import get_logger
from models.config import RagConfiguration, RagStore

logger = get_logger(__name__)


class PgVectorVectorStore(
    VectorStore
):  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    """Vector store backed by one OGX pgvector table.

    ``vector_store_id`` is the OGX vector-store identifier. The table name
    is ``vs_`` plus that identifier with unsupported characters replaced by
    underscores, matching ``PGVectorIndex.initialize``.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        vector_store_id: str,
        *,
        host: str = "localhost",
        port: int = 5432,
        database: str = "postgres",
        user: str = "postgres",
        password: Optional[str | SecretStr] = None,
        pool: Optional[asyncpg.Pool] = None,
        writable: bool = False,
        embedder: Optional[Embedder] = None,
        embedding_settings: Optional[EmbeddingSettings] = None,
        dimension: Optional[int] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> None:
        """Open a reader for one OGX pgvector table.

        Args:
            vector_store_id: OGX vector-store identifier. Selects the table;
                it is not interpolated into SQL unsanitized. A writable store
                uses one ``vs_`` table for this id.
            host: PostgreSQL host.
            port: PostgreSQL port.
            database: PostgreSQL database name (the pgvector ``db`` setting).
            user: PostgreSQL user.
            password: PostgreSQL password. ``SecretStr`` is unwrapped.
            pool: Existing asyncpg pool to use. When omitted, a pool is
                opened on the first search or readiness check.
            writable: When true, ``add_document`` writes this id's ``vs_``
                table. Static BYOK stores stay read-only.
            embedder: Embedder used when adding documents.
            embedding_settings: Optional settings passed to the embedder.
            dimension: Embedding width for a writable store.
            metadata: Metadata stored on the writable store row.

        Raises:
            ValueError: If `vector_store_id` is empty.

        """
        if not vector_store_id:
            raise ValueError("vector_store_id is required")

        self._bind_vector_store(vector_store_id)
        self._host = host
        self._port = port
        self._database = database
        self._user = user
        self._password = (
            password.get_secret_value() if isinstance(password, SecretStr) else password
        )
        self._pool = pool
        self._pool_lock = asyncio.Lock()
        self._owns_pool = pool is None
        self._writable = writable
        self._embedder = embedder
        self._embedding_settings = embedding_settings
        self._dimension = dimension
        self.metadata: dict[str, Any] = dict(metadata or {})

    def _bind_vector_store(self, vector_store_id: str) -> None:
        """Point this store at the ``vs_`` table for ``vector_store_id``."""
        self.vector_store_id = vector_store_id
        self.table_name = _table_name(vector_store_id)
        self._search_sql = _search_sql(self.table_name)

    async def search(  # pylint: disable=too-many-locals,too-many-branches
        self,
        embeddings: list[list[float]],
        limit: int = 5,
        threshold: float = 0.0,
    ) -> list[KnowledgeMatch]:
        """Search the pgvector table and return the best matches.

        Each query vector is limited to `limit` nearest rows. Matches are
        then merged by chunk id, keeping the highest score, and rows below
        `threshold` are dropped. Distance is cosine (``<=>``); the score
        is ``1 / distance`` (infinite when the distance is zero), which is
        how OGX ranks pgvector hits.

        Args:
            embeddings: Query embedding vectors.
            limit: Maximum number of matches to return.
            threshold: Minimum similarity score to return.

        Returns:
            Matches ordered by score, highest first, at most `limit` of them.

        """
        if not embeddings:
            return []

        pool = await self._ensure_pool()
        best: dict[str, KnowledgeMatch] = {}
        async with pool.acquire() as connection:
            for embedding in embeddings:
                vector = (
                    "["
                    + ",".join(format(float(value), ".16g") for value in embedding)
                    + "]"
                )
                rows = await connection.fetch(self._search_sql, vector, limit)
                for row in rows:
                    distance = float(row["distance"])
                    score = float("inf") if distance == 0 else 1.0 / distance
                    if score < threshold:
                        continue

                    document = row["document"]
                    if isinstance(document, str):
                        document = json.loads(document)
                    if not isinstance(document, Mapping):
                        raise ValueError(
                            "pgvector document column must be a JSON object"
                        )

                    content_text = row["content_text"]
                    content = (
                        content_text
                        if isinstance(content_text, str)
                        else _interleaved_content_as_str(document.get("content"))
                    )
                    stored_id = document.get("chunk_id")
                    row_id = row["id"]
                    chunk_id = (
                        stored_id
                        if isinstance(stored_id, str) and stored_id
                        else "" if row_id is None else str(row_id)
                    )
                    chunk_metadata = document.get("chunk_metadata")
                    source: Optional[str] = None
                    if isinstance(chunk_metadata, Mapping):
                        raw_source = chunk_metadata.get("source")
                        if raw_source is not None:
                            source = (
                                raw_source
                                if isinstance(raw_source, str)
                                else str(raw_source)
                            )
                    raw_metadata = document.get("metadata")
                    metadata = (
                        dict(raw_metadata) if isinstance(raw_metadata, Mapping) else {}
                    )

                    current = best.get(chunk_id)
                    if current is None or score > current.score:
                        best[chunk_id] = KnowledgeMatch(
                            content=content,
                            score=score,
                            id=chunk_id,
                            source=source,
                            metadata=metadata,
                        )

        ranked = sorted(best.values(), key=lambda match: match.score, reverse=True)
        return ranked[:limit]

    async def table_exists(self) -> bool:
        """Return whether this store's table is visible on the search path.

        Returns:
            True when ``to_regclass`` resolves the quoted table name.

        """
        pool = await self._ensure_pool()
        quoted_table = '"' + self.table_name.replace('"', '""') + '"'
        async with pool.acquire() as connection:
            found = await connection.fetchval(
                "SELECT to_regclass($1) IS NOT NULL", quoted_table
            )
        return bool(found)

    async def close(self) -> None:
        """Close the pool this store opened.

        A pool passed to the constructor stays open; its owner closes it.
        """
        if not self._owns_pool or self._pool is None:
            return
        pool = self._pool
        self._pool = None
        await pool.close()

    async def add_document(self, document: KnowledgeDocument) -> None:
        """Chunk and embed ``document``, then insert it under this vector id.

        A blank document is recorded with no chunks and does not call the
        embedder. The insert runs in one transaction.

        Args:
            document: Document text to store under this vector id.

        Raises:
            VectorStoreReadOnlyError: This store was opened read-only.

        """
        if not self._writable or self._embedder is None:
            raise VectorStoreReadOnlyError(self.vector_store_id)
        from knowledge.processing.chunking import (  # pylint: disable=import-outside-toplevel
            chunk_document,
        )
        from knowledge.processing.embedding import (  # pylint: disable=import-outside-toplevel
            embed_chunks,
        )

        chunks = await asyncio.to_thread(chunk_document, document)
        stamped = [
            _stamp_chunk(chunk, document, self.vector_store_id) for chunk in chunks
        ]
        embeddings = await embed_chunks(
            stamped, self._embedder, settings=self._embedding_settings
        )
        quoted = _quote_ident(self.table_name)
        pool = await self._ensure_pool()
        async with pool.acquire() as connection:
            async with connection.transaction():
                record = await _read_record(connection, self.table_name)
                documents = dict(record.get("documents") or {})
                await connection.execute(
                    f"DELETE FROM {quoted} "
                    "WHERE document->'chunk_metadata'->>'document_id' = $1",
                    document.id,
                )
                for chunk, embedding in zip(stamped, embeddings):
                    await connection.execute(
                        f"INSERT INTO {quoted} "
                        "(id, document, embedding, content_text) "
                        "VALUES ($1, $2::jsonb, $3::vector, $4)",
                        chunk.id,
                        json.dumps(_ogx_document(chunk, document)),
                        _vector_literal(embedding),
                        chunk.content,
                    )
                documents[document.id] = [chunk.id for chunk in stamped]
                record["documents"] = documents
                record["usage_bytes"] = await _usage_bytes(connection, quoted)
                record["last_active_at"] = int(time.time())
                await _write_record(connection, self.table_name, record)

    async def remove_document(self, document_id: str) -> bool:
        """Delete one document's rows from this vector id's table.

        Args:
            document_id: Document id passed to ``add_document``.

        Returns:
            True when the document was recorded.

        Raises:
            VectorStoreReadOnlyError: This store was opened read-only.

        """
        if not self._writable:
            raise VectorStoreReadOnlyError(self.vector_store_id)
        quoted = _quote_ident(self.table_name)
        pool = await self._ensure_pool()
        async with pool.acquire() as connection:
            async with connection.transaction():
                record = await _read_record(connection, self.table_name)
                documents = dict(record.get("documents") or {})
                removed = documents.pop(document_id, None) is not None
                await connection.execute(
                    f"DELETE FROM {quoted} "
                    "WHERE document->'chunk_metadata'->>'document_id' = $1",
                    document_id,
                )
                record["documents"] = documents
                record["usage_bytes"] = await _usage_bytes(connection, quoted)
                record["last_active_at"] = int(time.time())
                await _write_record(connection, self.table_name, record)
        return removed

    async def document_ids(self) -> list[str]:
        """Return document ids recorded on this vector id."""
        pool = await self._ensure_pool()
        async with pool.acquire() as connection:
            record = await _read_record(connection, self.table_name)
        documents = record.get("documents") or {}
        return sorted(str(document_id) for document_id in documents)

    async def details(self) -> VectorStoreDetails:
        """Return the record stored in this table's comment."""
        pool = await self._ensure_pool()
        async with pool.acquire() as connection:
            record = await _read_record(connection, self.table_name)
        return _details_from_record(record, self.vector_store_id)

    async def update_details(
        self,
        *,
        expires_at: Optional[int] = None,
        metadata: Optional[dict[str, Any]] = None,
        update_expires: bool = False,
    ) -> VectorStoreDetails:
        """Update expiry or metadata without rewriting embeddings.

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
        if not self._writable:
            raise VectorStoreReadOnlyError(self.vector_store_id)
        pool = await self._ensure_pool()
        async with pool.acquire() as connection:
            async with connection.transaction():
                record = await _read_record(connection, self.table_name)
                if update_expires:
                    record["expires_at"] = expires_at
                if metadata is not None:
                    record["metadata"] = dict(metadata)
                    self.metadata = dict(metadata)
                record["last_active_at"] = int(time.time())
                await _write_record(connection, self.table_name, record)
        return await self.details()

    async def delete_table(self) -> None:
        """Drop this vector id's table. The database stays.

        Raises:
            VectorStoreReadOnlyError: This store was opened read-only.

        """
        if not self._writable:
            raise VectorStoreReadOnlyError(self.vector_store_id)
        pool = await self._ensure_pool()
        async with pool.acquire() as connection:
            await connection.execute(
                f"DROP TABLE IF EXISTS {_quote_ident(self.table_name)}"
            )

    async def rename(self, vector_store_id: str, name: str) -> None:
        """Rename this vector id's table.

        Args:
            vector_store_id: New id. The table becomes ``vs_`` plus that id
                with unsupported characters replaced by underscores.
            name: Display name stored with the store.

        Raises:
            VectorStoreReadOnlyError: This store was opened read-only.
            DynamicStoreExistsError: ``vector_store_id`` already has a table.

        """
        if not self._writable:
            raise VectorStoreReadOnlyError(self.vector_store_id)
        new_table = _table_name(vector_store_id)
        pool = await self._ensure_pool()
        async with pool.acquire() as connection:
            async with connection.transaction():
                if new_table != self.table_name:
                    existing = await connection.fetchval(
                        "SELECT to_regclass($1) IS NOT NULL",
                        _quote_ident(new_table),
                    )
                    if existing:
                        raise DynamicStoreExistsError(vector_store_id)
                    await connection.execute(
                        f"ALTER TABLE {_quote_ident(self.table_name)} "
                        f"RENAME TO {_quote_ident(new_table)}"
                    )
                await connection.execute(
                    f"UPDATE {_quote_ident(new_table)} SET document = jsonb_set("
                    "document, '{metadata,vector_store_id}', to_jsonb($1::text))",
                    vector_store_id,
                )
                record = await _read_record(connection, new_table)
                record["id"] = vector_store_id
                record["name"] = name
                record["last_active_at"] = int(time.time())
                await _write_record(connection, new_table, record)
        self._bind_vector_store(vector_store_id)

    @classmethod
    async def create(  # pylint: disable=too-many-arguments
        cls,
        vector_store_id: str,
        *,
        name: str,
        dimension: int,
        embedder: Embedder,
        pool: asyncpg.Pool,
        embedding_settings: Optional[EmbeddingSettings] = None,
        metadata: Optional[dict[str, Any]] = None,
        expires_at: Optional[int] = None,
    ) -> Self:
        """Create one empty ``vs_`` table and return a writable reader for it.

        Args:
            vector_store_id: Public source name, ``dynamic-<store name>``.
            name: Display name stored with the table.
            dimension: Width of the ``vector`` column.
            embedder: Embedder used by later ``add_document`` calls.
            pool: Pool for the configured dynamic database.
            embedding_settings: Optional settings passed to the embedder.
            metadata: Metadata stored with the store.
            expires_at: Optional expiry timestamp. It is stored and not swept.

        Returns:
            A writable store for ``vector_store_id``.

        Raises:
            DynamicStoreExistsError: That vector id already has a table.

        """
        now = int(time.time())
        stored_metadata = dict(metadata or {})
        await _insert_empty_table(
            pool,
            vector_store_id,
            dimension,
            {
                "id": vector_store_id,
                "name": name,
                "created_at": now,
                "last_active_at": now,
                "expires_at": expires_at,
                "metadata": stored_metadata,
                "usage_bytes": 0,
                "documents": {},
            },
        )
        return cls(
            vector_store_id,
            pool=pool,
            writable=True,
            embedder=embedder,
            embedding_settings=embedding_settings,
            dimension=dimension,
            metadata=stored_metadata,
        )

    async def _ensure_pool(self) -> asyncpg.Pool:
        """Return the connection pool, opening it on first use."""
        if self._pool is not None:
            return self._pool
        async with self._pool_lock:
            if self._pool is None:
                self._pool = await asyncpg.create_pool(
                    host=self._host,
                    port=self._port,
                    database=self._database,
                    user=self._user,
                    password=self._password,
                    min_size=1,
                    max_size=10,
                    command_timeout=30.0,
                )
            return self._pool


class PgVectorKnowledgeSource(VectorStoreKnowledgeSource):
    """Knowledge source that embeds queries and searches an OGX pgvector table.

    ``_pgvector`` is the concrete store held by ``store``. It is kept aside so
    readiness and shutdown can call pgvector-specific methods.

    Convenience wrapper around :class:`VectorStoreKnowledgeSource` that
    builds its :class:`PgVectorVectorStore` from PostgreSQL connection
    settings, so callers don't construct the store separately.
    """

    _pgvector: PgVectorVectorStore

    def __init__(  # pylint: disable=too-many-arguments,too-many-locals
        self,
        name: str,
        vector_store_id: str,
        embedder: Embedder,
        *,
        host: str = "localhost",
        port: int = 5432,
        database: str = "postgres",
        user: str = "postgres",
        password: Optional[str | SecretStr] = None,
        embedding_settings: Optional[EmbeddingSettings] = None,
        max_matches: int = 5,
        score_threshold: float = 0.0,
        score_multiplier: float = 1.0,
        mode: Optional[set[Literal["tool", "auto"]]] = None,
        pool: Optional[asyncpg.Pool] = None,
        writable: bool = False,
        dimension: Optional[int] = None,
    ) -> None:
        """Build a pgvector-backed knowledge source.

        Args:
            name: Name of this knowledge source.
            vector_store_id: OGX vector-store identifier whose table is read.
            embedder: Embedder used to embed search queries.
            host: PostgreSQL host.
            port: PostgreSQL port.
            database: PostgreSQL database name (the pgvector ``db`` setting).
            user: PostgreSQL user.
            password: PostgreSQL password. ``SecretStr`` is unwrapped.
            embedding_settings: Optional settings to use for the embedding.
            max_matches: Maximum number of matches to return.
            score_threshold: Minimum similarity score to return.
            score_multiplier: Weight applied after merged matches are ranked.
                The cutoff uses the raw score.
            mode: How this source is exposed -- ``'tool'``, ``'auto'``, or
                both. Defaults to ``{'tool'}``.
            pool: Existing asyncpg pool. When omitted, the store opens one.
            writable: When true, ``add_document`` writes this vector id.
            dimension: Embedding width for a writable store.

        """
        store = PgVectorVectorStore(
            vector_store_id,
            host=host,
            port=port,
            database=database,
            user=user,
            password=password,
            pool=pool,
            writable=writable,
            embedder=embedder if writable else None,
            embedding_settings=embedding_settings,
            dimension=dimension,
        )
        super().__init__(
            name=name,
            store=store,
            embedder=embedder,
            embedding_settings=embedding_settings,
            max_matches=max_matches,
            score_threshold=score_threshold,
            score_multiplier=score_multiplier,
            mode=mode if mode is not None else {"tool"},
        )
        self._pgvector = store

    async def readiness(self) -> KnowledgeReadiness:
        """Report whether the pgvector table can be reached.

        A missing table or a connection failure is ``not_ready``. A reachable
        table is ``ready``.

        Returns:
            Readiness of this source.

        """
        try:
            found = await self._pgvector.table_exists()
        except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as exc:
            logger.warning(
                "pgvector knowledge source %s is not ready: %s",
                self.name,
                exc,
            )
            return KnowledgeReadiness(status="not_ready", message=str(exc))
        if not found:
            return KnowledgeReadiness(
                status="not_ready",
                message=(
                    f"pgvector table {self._pgvector.table_name} for "
                    f"vector_store_id={self._pgvector.vector_store_id!r} was not found"
                ),
            )
        return KnowledgeReadiness(status="ready", message="pgvector table reachable")

    async def document_ids(self) -> list[str]:
        """Return document ids recorded on this source's vector id."""
        return await self._pgvector.document_ids()

    @property
    def metadata(self) -> dict[str, Any]:
        """Return metadata stored with this source."""
        return dict(self._pgvector.metadata)

    async def details(self) -> VectorStoreDetails:
        """Return the record stored in this source's table comment."""
        return await self._pgvector.details()

    async def update_details(
        self,
        *,
        expires_at: Optional[int] = None,
        metadata: Optional[dict[str, Any]] = None,
        update_expires: bool = False,
    ) -> VectorStoreDetails:
        """Update expiry or metadata without rewriting embeddings.

        Args:
            expires_at: New expiry timestamp. Used when ``update_expires``
                is true.
            metadata: Metadata that replaces the stored dictionary.
            update_expires: When true, store ``expires_at`` even if it is
                None.

        Returns:
            The record after the update.

        """
        return await self._pgvector.update_details(
            expires_at=expires_at,
            metadata=metadata,
            update_expires=update_expires,
        )

    async def delete_store(self) -> None:
        """Drop this source's table. The database stays."""
        await self._pgvector.delete_table()

    async def rename(self, store_name: str) -> None:
        """Rename this source to ``dynamic-<store_name>`` without re-embedding.

        Args:
            store_name: New name. The vector id becomes ``dynamic-`` plus
                that name.

        """
        vector_store_id = dynamic_source_name(store_name)
        await self._pgvector.rename(vector_store_id, store_name)
        self.name = vector_store_id

    @classmethod
    async def create(  # pylint: disable=too-many-arguments
        cls,
        store_name: str,
        *,
        dimension: int,
        embedder: Embedder,
        pool: asyncpg.Pool,
        embedding_settings: Optional[EmbeddingSettings] = None,
        max_matches: int = 5,
        score_threshold: float = 0.0,
        score_multiplier: float = 1.0,
        metadata: Optional[dict[str, Any]] = None,
        expires_at: Optional[int] = None,
    ) -> Self:
        """Create an empty runtime store named ``dynamic-<store_name>``.

        Args:
            store_name: Name from the vector-store create request.
            dimension: Width of the embedding vectors.
            embedder: Embedder used to ingest documents and embed queries.
            pool: Pool for the configured dynamic database.
            embedding_settings: Optional settings passed to the embedder.
            max_matches: Maximum number of matches to return.
            score_threshold: Minimum raw similarity score to return.
            score_multiplier: Weight applied after merged matches are ranked.
            metadata: Metadata stored with the store.
            expires_at: Optional expiry timestamp. It is stored and not swept.

        Returns:
            A writable source whose name is ``dynamic-<store_name>``.

        Raises:
            DynamicStoreExistsError: That source name already has a row.

        """
        vector_store_id = dynamic_source_name(store_name)
        await PgVectorVectorStore.create(
            vector_store_id,
            name=store_name,
            dimension=dimension,
            embedder=embedder,
            pool=pool,
            embedding_settings=embedding_settings,
            metadata=metadata,
            expires_at=expires_at,
        )
        return cls(
            name=vector_store_id,
            vector_store_id=vector_store_id,
            embedder=embedder,
            embedding_settings=embedding_settings,
            max_matches=max_matches,
            score_threshold=score_threshold,
            score_multiplier=score_multiplier,
            mode={"tool"},
            pool=pool,
            writable=True,
            dimension=dimension,
        )

    async def close(self) -> None:
        """Close the pool this source opened, if it owns one."""
        await self._pgvector.close()

    @classmethod
    def from_rag_configuration(cls, rag: RagConfiguration, store: RagStore) -> Self:
        """Build a pgvector source for one BYOK store.

        Args:
            rag: RAG configuration. Supplies retrieval mode and the BYOK
                chunk limit used as ``max_matches``.
            store: pgvector store entry to read. Connection fields and
                ``score_multiplier`` are taken from the store. The cutoff
                uses the raw score; the multiplier is applied after merged
                matches are ranked.

        Returns:
            A source named ``store.rag_id``. The connection pool opens on
            the first search or readiness check.

        Raises:
            ValueError: If ``store`` is not a pgvector store, or a required
                connection field is missing or the port is not an integer.

        """
        if store.backend != "pgvector":
            raise ValueError(
                "Cannot build a pgvector knowledge source for backend "
                f"{store.backend!r}"
            )
        return cls(
            name=store.rag_id,
            vector_store_id=store.vector_db_id,
            embedder=embedder_for_model(store.embedding_model),
            host=_required_text(store.host, "host", store.rag_id),
            port=_connection_port(store.port, store.rag_id),
            database=_required_text(store.db, "db", store.rag_id),
            user=_required_text(store.user, "user", store.rag_id),
            password=store.password,
            embedding_settings={"dimensions": store.embedding_dimension},
            max_matches=rag.byok.max_chunks,
            score_threshold=store.relevance_cutoff_score,
            score_multiplier=store.score_multiplier,
            mode=retrieval_mode(rag, store.rag_id),
        )


def _required_text(value: Optional[str], field_name: str, rag_id: str) -> str:
    """Return a required pgvector connection string.

    Args:
        value: Configured field value.
        field_name: Configuration field name, used in the error.
        rag_id: Store whose field is missing.

    Returns:
        ``value`` when it is a non-empty string.

    Raises:
        ValueError: If ``value`` is missing or empty.

    """
    if not value:
        raise ValueError(f"{field_name} is required for pgvector store {rag_id!r}")
    return value


def _connection_port(port: Optional[str | int], rag_id: str) -> int:
    """Return a pgvector port as an integer.

    Args:
        port: Configured port, either an int or a decimal string.
        rag_id: Store whose port is being read.

    Returns:
        The port number.

    Raises:
        ValueError: If ``port`` is missing or not an integer.

    """
    if isinstance(port, int):
        return port
    if isinstance(port, str):
        try:
            return int(port)
        except ValueError as error:
            raise ValueError(
                f"port for pgvector store {rag_id!r} must be an integer, got {port!r}"
            ) from error
    raise ValueError(f"port is required for pgvector store {rag_id!r}")


def _vector_literal(embedding: Sequence[float]) -> str:
    """Format one embedding as a pgvector text literal."""
    return "[" + ",".join(format(float(value), ".16g") for value in embedding) + "]"


def _stamp_chunk(
    chunk: KnowledgeChunk, document: KnowledgeDocument, store_id: str
) -> KnowledgeChunk:
    """Copy ``chunk`` with document and store metadata."""
    metadata = dict(chunk.metadata)
    metadata["document_id"] = document.id
    metadata["vector_store_id"] = store_id
    return replace(chunk, source=document.url, metadata=metadata)


async def _insert_empty_table(
    pool: asyncpg.Pool,
    vector_store_id: str,
    dimension: int,
    record: Mapping[str, Any],
) -> None:
    """Create one empty ``vs_`` table and store its record as the comment.

    Args:
        pool: Pool for the configured dynamic database.
        vector_store_id: Public source name. Names the table.
        dimension: Width of the ``vector`` column.
        record: Store record written into the table comment.

    Raises:
        DynamicStoreExistsError: That vector id already has a table.

    """
    table_name = _table_name(vector_store_id)
    quoted = _quote_ident(table_name)
    async with pool.acquire() as connection:
        async with connection.transaction():
            await connection.execute("CREATE EXTENSION IF NOT EXISTS vector")
            existing = await connection.fetchval(
                "SELECT to_regclass($1) IS NOT NULL", quoted
            )
            if existing:
                raise DynamicStoreExistsError(vector_store_id)
            await connection.execute(
                f"CREATE TABLE {quoted} ("
                "id TEXT PRIMARY KEY, document JSONB, "
                f"embedding vector({int(dimension)}), "
                "content_text TEXT, tokenized_content TSVECTOR)"
            )
            await _write_record(connection, table_name, record)


def _details_from_record(
    record: Mapping[str, Any], fallback_id: str
) -> VectorStoreDetails:
    """Map a table comment onto the public store record."""
    raw_metadata = record.get("metadata") or {}
    metadata = dict(raw_metadata) if isinstance(raw_metadata, Mapping) else {}
    created_at = record.get("created_at")
    last_active_at = record.get("last_active_at")
    expires_at = record.get("expires_at")
    return VectorStoreDetails(
        id=str(record.get("id") or fallback_id),
        name=str(record.get("name") or fallback_id),
        created_at=int(created_at) if created_at is not None else int(time.time()),
        last_active_at=int(last_active_at) if last_active_at is not None else None,
        expires_at=int(expires_at) if expires_at is not None else None,
        usage_bytes=int(record.get("usage_bytes") or 0),
        metadata=metadata,
    )


def _table_name(vector_store_id: str) -> str:
    """Return the OGX table name for one vector id."""
    return "vs_" + re.sub(r"[^a-zA-Z0-9_]", "_", vector_store_id)


def _quote_ident(identifier: str) -> str:
    """Quote a sanitized SQL identifier."""
    return '"' + identifier.replace('"', '""') + '"'


def _search_sql(table_name: str) -> str:
    """Return the cosine search used for static and dynamic tables."""
    return (
        "SELECT id, document, content_text, "
        "embedding <=> $1::vector AS distance "
        f"FROM {_quote_ident(table_name)} "
        "ORDER BY distance "
        "LIMIT $2"
    )


def _ogx_document(chunk: KnowledgeChunk, document: KnowledgeDocument) -> dict[str, Any]:
    """Return the JSONB document OGX stores for one chunk."""
    return {
        "content": chunk.content,
        "chunk_id": chunk.id,
        "metadata": dict(chunk.metadata),
        "chunk_metadata": {"document_id": document.id, "source": chunk.source},
    }


async def _read_record(connection: Any, table_name: str) -> dict[str, Any]:
    """Return the store record kept in ``table_name``'s comment."""
    raw = await connection.fetchval(
        "SELECT obj_description(to_regclass($1), 'pg_class')",
        table_name,
    )
    if not isinstance(raw, str) or not raw:
        return {}
    parsed = json.loads(raw)
    return dict(parsed) if isinstance(parsed, Mapping) else {}


async def _write_record(
    connection: Any, table_name: str, record: Mapping[str, Any]
) -> None:
    """Store ``record`` in ``table_name``'s comment."""
    payload = json.dumps(record).replace("'", "''")
    await connection.execute(
        f"COMMENT ON TABLE {_quote_ident(table_name)} IS '{payload}'"
    )


async def _usage_bytes(connection: Any, quoted_table: str) -> int:
    """Return the UTF-8 size of chunk text in one ``vs_`` table."""
    statement = (
        "SELECT COALESCE(SUM(octet_length(content_text)), 0) FROM " + quoted_table
    )
    size = await connection.fetchval(statement)
    return int(size or 0)


async def list_dynamic_store_ids(pool: asyncpg.Pool) -> list[str]:
    """Return runtime vector ids that have a ``vs_`` table.

    Args:
        pool: Pool for the configured dynamic database.

    Returns:
        Store ids in creation order. A table counts when its comment id
        starts with ``dynamic-``.

    """
    async with pool.acquire() as connection:
        rows = await connection.fetch(
            "SELECT c.relname, obj_description(c.oid, 'pg_class') AS description "
            "FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relkind = 'r' AND c.relname LIKE 'vs_%' "
            "AND n.nspname = ANY (current_schemas(false))"
        )
    found: list[tuple[int, str]] = []
    for row in rows:
        description = row["description"]
        if not isinstance(description, str) or not description:
            continue
        try:
            record = json.loads(description)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, Mapping):
            continue
        store_id = record.get("id")
        if not isinstance(store_id, str) or not store_id.startswith(
            DYNAMIC_SOURCE_PREFIX
        ):
            continue
        created_at = record.get("created_at")
        found.append((int(created_at) if created_at is not None else 0, store_id))
    found.sort(key=lambda item: item[0])
    return [store_id for _created_at, store_id in found]


_DYNAMIC_POOLS: dict[tuple[str, int, str, str], asyncpg.Pool] = {}


async def dynamic_pg_pool(dynamic: Any) -> asyncpg.Pool:
    """Return the shared pool for a pgvector ``rag.dynamic`` block.

    Args:
        dynamic: ``DynamicRagConfiguration`` selecting the pgvector backend.

    Returns:
        A pool keyed by host, port, database, and user.

    """
    port = dynamic.port
    port_number = int(port) if not isinstance(port, int) else port
    password = dynamic.password
    secret = (
        password.get_secret_value() if isinstance(password, SecretStr) else password
    )
    key = (str(dynamic.host), port_number, str(dynamic.db), str(dynamic.user))
    pool = _DYNAMIC_POOLS.get(key)
    if pool is None:
        pool = await asyncpg.create_pool(
            host=key[0],
            port=port_number,
            database=key[2],
            user=key[3],
            password=secret,
            min_size=1,
            max_size=10,
            command_timeout=30.0,
        )
        _DYNAMIC_POOLS[key] = pool
    return pool


def _interleaved_content_as_str(content: Any) -> str:
    """Flatten OGX interleaved chunk content to text.

    Accepts the JSON shapes stored in ``document['content']``: a string, a
    ``{"type": "text"|"image", ...}`` object, or a list of those.

    Args:
        content: Chunk content from an embedded-chunk document.

    Returns:
        Text joined with spaces. Image items become ``<image>``.

    Raises:
        ValueError: If `content` is not one of those shapes.

    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(_interleaved_content_as_str(item) for item in content)
    if isinstance(content, Mapping):
        kind = content.get("type")
        if kind == "text":
            text = content.get("text", "")
            return text if isinstance(text, str) else str(text)
        if kind == "image":
            return "<image>"
    raise ValueError(f"Unsupported pgvector chunk content: {content!r}")
