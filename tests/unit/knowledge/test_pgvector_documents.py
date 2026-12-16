"""Unit tests for writing documents into one pgvector store per vector id."""

import copy
import json
import math
import re
from typing import Any, Optional

import pytest
from pydantic import SecretStr

from knowledge.errors import DynamicStoreExistsError
from knowledge.registry import KnowledgeSourceRegistry
from knowledge.sources.pgvector import PgVectorKnowledgeSource
from knowledge.types import KnowledgeChunk, KnowledgeDocument
from models.config import DynamicRagConfiguration, RagConfiguration
from utils.types import Singleton


class _Embedder:
    """Returns one fixed vector for every text."""

    def __init__(self) -> None:
        """Start with no recorded calls."""
        self.documents: list[str | list[str]] = []

    async def embed_documents(self, documents: str | list[str], *, settings=None):
        """Record document texts and return a 4-d vector for each."""
        del settings
        self.documents.append(documents)
        texts = [documents] if isinstance(documents, str) else documents
        return _Result([[1.0, 0.0, 0.0, 0.0] for _text in texts])

    async def embed_query(self, query: str, *, settings=None):
        """Return the same vector used for documents."""
        del query, settings
        return _Result([[1.0, 0.0, 0.0, 0.0]])


class _Result:  # pylint: disable=too-few-public-methods
    """Embedding result with a public ``embeddings`` list."""

    def __init__(self, embeddings: list[list[float]]) -> None:
        """Store ``embeddings``."""
        self.embeddings = embeddings


class _Database:  # pylint: disable=too-few-public-methods
    """One entry per ``vs_`` table in the shared database."""

    def __init__(self) -> None:
        """Start empty."""
        self.tables: dict[str, dict[str, Any]] = {}


class _Connection:
    """Enough of an asyncpg connection to exercise the dynamic SQL."""

    def __init__(self, database: _Database) -> None:
        """Query ``database``."""
        self._database = database

    def transaction(self) -> "_Transaction":
        """Return a transaction that restores ``database`` on failure."""
        return _Transaction(self._database)

    async def execute(self, sql: str, *args: Any) -> None:
        """Apply one write statement."""
        _apply(self._database, sql, args)

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        """Return rows for one read statement."""
        return _query(self._database, sql, args)

    async def fetchval(self, sql: str, *args: Any) -> Any:
        """Return the first column of the first row, or None."""
        rows = await self.fetch(sql, *args)
        if not rows:
            return None
        return next(iter(rows[0].values()))


class _Transaction:
    """Restore the in-memory tables when the block raises."""

    def __init__(self, database: _Database) -> None:
        """Remember ``database``."""
        self._database = database
        self._saved: Optional[_Database] = None

    async def __aenter__(self) -> "_Transaction":
        """Copy the tables."""
        self._saved = copy.deepcopy(self._database)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        _exc: BaseException | None,
        _tb: object,
    ) -> None:
        """Put the tables back when the block raised."""
        if exc_type is not None and self._saved is not None:
            self._database.tables = self._saved.tables


class _Pool:  # pylint: disable=too-few-public-methods
    """Pool whose ``acquire`` returns one shared connection."""

    def __init__(self, database: _Database) -> None:
        """Serve ``database``."""
        self._connection = _Connection(database)

    def acquire(self) -> "_Acquire":
        """Return the shared connection."""
        return _Acquire(self._connection)


class _Acquire:
    """Async context manager around one connection."""

    def __init__(self, connection: _Connection) -> None:
        """Hold ``connection``."""
        self._connection = connection

    async def __aenter__(self) -> _Connection:
        """Return the connection."""
        return self._connection

    async def __aexit__(self, *_args: object) -> None:
        """Release nothing."""


def _chunks(document: KnowledgeDocument) -> list[KnowledgeChunk]:
    """Return one chunk so tests do not load Docling models."""
    if not document.content.strip():
        return []
    return [
        KnowledgeChunk(
            content=document.content,
            id=f"{document.id}-chunk",
            source=document.url,
        )
    ]


def _apply(  # pylint: disable=too-many-return-statements,too-many-branches
    database: _Database, sql: str, args: tuple[Any, ...]
) -> None:
    """Apply a write against one ``vs_`` table."""
    if sql.startswith("CREATE EXTENSION"):
        return
    if sql.startswith("CREATE TABLE"):
        database.tables.setdefault(_table_in(sql), {"comment": None, "rows": []})
        return
    if sql.startswith("COMMENT ON TABLE"):
        table = database.tables[_table_in(sql)]
        payload = sql.split(" IS '", 1)[1][:-1].replace("''", "'")
        table["comment"] = json.loads(payload)
        return
    if sql.startswith("INSERT INTO"):
        document = json.loads(args[1])
        database.tables[_table_in(sql)]["rows"].append(
            {
                "id": args[0],
                "document": document,
                "content_text": args[3],
                "embedding": args[2],
            }
        )
        return
    if sql.startswith("DELETE FROM"):
        document_id = args[0]
        table = database.tables[_table_in(sql)]
        table["rows"] = [
            row
            for row in table["rows"]
            if row["document"]["chunk_metadata"]["document_id"] != document_id
        ]
        return
    if sql.startswith("UPDATE"):
        for row in database.tables[_table_in(sql)]["rows"]:
            row["document"]["metadata"]["vector_store_id"] = args[0]
        return
    if sql.startswith("ALTER TABLE"):
        match = re.search(r'ALTER TABLE "([^"]+)" RENAME TO "([^"]+)"', sql)
        assert match is not None
        database.tables[match.group(2)] = database.tables.pop(match.group(1))


def _query(  # pylint: disable=too-many-return-statements
    database: _Database, sql: str, args: tuple[Any, ...]
) -> list[dict[str, Any]]:
    """Answer a read against one ``vs_`` table."""
    if sql.startswith("SELECT to_regclass"):
        name = str(args[0]).strip('"')
        return [{"exists": name in database.tables}]
    if sql.startswith("SELECT obj_description"):
        table = database.tables.get(str(args[0]))
        if table is None or table["comment"] is None:
            return []
        return [{"description": json.dumps(table["comment"])}]
    if sql.startswith("SELECT COALESCE"):
        table = database.tables[_table_in(sql)]
        size = sum(
            len(str(row["content_text"]).encode("utf-8")) for row in table["rows"]
        )
        return [{"usage": size}]
    if sql.startswith("SELECT id, document"):
        return _search(database, sql, args)
    if sql.startswith("SELECT c.relname"):
        return [
            {
                "relname": name,
                "description": (
                    None if table["comment"] is None else json.dumps(table["comment"])
                ),
            }
            for name, table in database.tables.items()
        ]
    return []


def _table_in(sql: str) -> str:
    """Return the first quoted identifier in ``sql``."""
    match = re.search(r'"([^"]+)"', sql)
    assert match is not None
    return match.group(1)


def _search(
    database: _Database, sql: str, args: tuple[Any, ...]
) -> list[dict[str, Any]]:
    """Rank one table's chunks by cosine distance."""
    query = [float(value) for value in str(args[0]).strip("[]").split(",") if value]
    limit = int(args[1])
    ranked: list[dict[str, Any]] = []
    for row in database.tables[_table_in(sql)]["rows"]:
        embedding = [
            float(value)
            for value in str(row["embedding"]).strip("[]").split(",")
            if value
        ]
        ranked.append({**row, "distance": _cosine_distance(query, embedding)})
    ranked.sort(key=lambda row: row["distance"])
    return ranked[:limit]


def _cosine_distance(left: list[float], right: list[float]) -> float:
    """Return pgvector cosine distance, ``1 - cosine similarity``."""
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        return 1.0
    return 1.0 - dot / (left_norm * right_norm)


@pytest.fixture(name="pool")
def pool_fixture(monkeypatch: pytest.MonkeyPatch) -> _Pool:
    """Provide an in-memory pool and a fake chunker."""
    monkeypatch.setattr("knowledge.processing.chunking.chunk_document", _chunks)
    return _Pool(_Database())


@pytest.fixture(name="embedder")
def embedder_fixture() -> _Embedder:
    """Provide a fake embedder."""
    return _Embedder()


@pytest.fixture(autouse=True)
def _reset_registry():
    """Drop the knowledge-source registry between tests."""
    # pylint: disable=protected-access
    Singleton._instances.pop(KnowledgeSourceRegistry, None)
    yield
    Singleton._instances.pop(KnowledgeSourceRegistry, None)


async def _create(
    pool: _Pool, name: str, embedder: _Embedder, **kwargs: Any
) -> PgVectorKnowledgeSource:
    """Create one writable source in ``pool``."""
    return await PgVectorKnowledgeSource.create(
        name,
        dimension=4,
        embedder=embedder,  # type: ignore[arg-type]
        pool=pool,  # type: ignore[arg-type]
        embedding_settings={"dimensions": 4},
        score_threshold=0.3,
        **kwargs,
    )


@pytest.mark.asyncio
async def test_two_vector_ids_share_one_database_and_do_not_share_hits(
    pool: _Pool, embedder: _Embedder
) -> None:
    """Two vector ids in one database keep separate rows."""
    docs = await _create(pool, "docs", embedder)
    runbooks = await _create(pool, "runbooks", embedder)
    await docs.add_document(
        KnowledgeDocument(content="pod restart notes", url="notes.md", id="file-1")
    )

    found = await docs.search("restart")
    assert [match.content for match in found] == ["pod restart notes"]
    assert found[0].metadata["vector_store_id"] == "dynamic-docs"
    assert await runbooks.search("restart") == []
    assert await docs.document_ids() == ["file-1"]


@pytest.mark.asyncio
async def test_blank_document_is_recorded_without_embedding(
    pool: _Pool, embedder: _Embedder
) -> None:
    """Empty text is listed and does not call the embedder."""
    source = await _create(pool, "docs", embedder)
    await source.add_document(
        KnowledgeDocument(content="  ", url="empty.md", id="file-1")
    )
    assert await source.document_ids() == ["file-1"]
    assert embedder.documents == []


@pytest.mark.asyncio
async def test_remove_document_drops_its_chunks(
    pool: _Pool, embedder: _Embedder
) -> None:
    """Deleting a document removes its chunks from that vector id."""
    source = await _create(pool, "docs", embedder)
    await source.add_document(
        KnowledgeDocument(content="keep me", url="keep.md", id="keep")
    )
    await source.add_document(
        KnowledgeDocument(content="drop me", url="drop.md", id="drop")
    )

    assert await source.remove_document("drop") is True
    assert await source.document_ids() == ["keep"]
    contents = [match.content for match in await source.search("me")]
    assert contents == ["keep me"]
    assert await source.remove_document("missing") is False


@pytest.mark.asyncio
async def test_create_rejects_a_duplicate_vector_id(
    pool: _Pool, embedder: _Embedder
) -> None:
    """A second store with the same vector id is rejected."""
    await _create(pool, "docs", embedder)
    with pytest.raises(DynamicStoreExistsError, match="dynamic-docs"):
        await _create(pool, "docs", embedder)


@pytest.mark.asyncio
async def test_initialize_registers_existing_pgvector_stores(
    pool: _Pool, embedder: _Embedder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Registry initialize loads one source per dynamic vector id."""
    await _create(pool, "docs", embedder)
    await _create(pool, "runbooks", embedder)

    async def _pool(_dynamic: object) -> _Pool:
        return pool

    monkeypatch.setattr("knowledge.registry.dynamic_pg_pool", _pool)
    monkeypatch.setattr(
        "knowledge.registry.embedder_for_model", lambda _model: embedder
    )
    rag = RagConfiguration(
        dynamic=DynamicRagConfiguration(
            backend="pgvector",
            embedding_dimension=4,
            host="localhost",
            port=5432,
            db="lcs",
            user="lcs",
            password=SecretStr("secret"),
        )
    )

    await KnowledgeSourceRegistry().initialize(rag)

    names = [source.name for source in KnowledgeSourceRegistry().list_sources()]
    assert names == ["dynamic-docs", "dynamic-runbooks"]
