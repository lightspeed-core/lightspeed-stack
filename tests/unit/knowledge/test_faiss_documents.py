"""Unit tests for writing documents into one FAISS index per vector id."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from knowledge.errors import DynamicStoreExistsError, VectorStoreReadOnlyError
from knowledge.registry import KnowledgeSourceRegistry
from knowledge.sources.faiss import FaissKnowledgeSource, FaissVectorStore
from knowledge.sources.pgvector import PgVectorVectorStore
from knowledge.types import KnowledgeChunk, KnowledgeDocument
from models.config import (
    ByokConfiguration,
    DynamicRagConfiguration,
    RagConfiguration,
    RagStore,
)
from utils.types import Singleton


class _Embedder:
    """Returns one fixed vector for every text."""

    def __init__(self) -> None:
        """Start with no recorded calls."""
        self.documents: list[str | list[str]] = []
        self.queries: list[str] = []

    async def embed_documents(self, documents: str | list[str], *, settings=None):
        """Record document texts and return a 4-d vector for each."""
        del settings
        self.documents.append(documents)
        texts = [documents] if isinstance(documents, str) else documents
        return SimpleNamespace(embeddings=[[1.0, 0.0, 0.0, 0.0] for _text in texts])

    async def embed_query(self, query: str, *, settings=None):
        """Record a query and return the same vector used for documents."""
        del settings
        self.queries.append(query)
        return SimpleNamespace(embeddings=[[1.0, 0.0, 0.0, 0.0]])


class _Named:  # pylint: disable=too-few-public-methods
    """Stand-in for a static source while registry tests load runtime ids."""

    def __init__(self, name: str) -> None:
        """Remember ``name``."""
        self.name = name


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


def _create(
    path: Path, name: str, embedder: _Embedder, **kwargs: object
) -> FaissKnowledgeSource:
    """Create one writable source in ``path``."""
    return FaissKnowledgeSource.create(
        path,
        name,
        dimension=4,
        embedder=embedder,  # type: ignore[arg-type]
        embedding_settings={"dimensions": 4},
        score_threshold=0.3,
        **kwargs,  # type: ignore[arg-type]
    )


@pytest.fixture(name="db_path")
def db_path_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point document writes at a temp sqlite file and a fake chunker."""
    monkeypatch.setattr("knowledge.processing.chunking.chunk_document", _chunks)
    return tmp_path / "dynamic.db"


@pytest.fixture(name="embedder")
def embedder_fixture() -> _Embedder:
    """Provide a fake embedder shared by stores in one test."""
    return _Embedder()


@pytest.fixture(autouse=True)
def _reset_registry():
    """Drop the knowledge-source registry between tests."""
    # pylint: disable=protected-access
    Singleton._instances.pop(KnowledgeSourceRegistry, None)
    yield
    Singleton._instances.pop(KnowledgeSourceRegistry, None)


@pytest.mark.asyncio
async def test_two_vector_ids_share_one_file_and_do_not_share_hits(
    db_path: Path, embedder: _Embedder
) -> None:
    """Two vector ids in one file keep separate indexes."""
    docs = _create(db_path, "docs", embedder)
    runbooks = _create(db_path, "runbooks", embedder)

    assert docs.name == "dynamic-docs"
    assert runbooks.name == "dynamic-runbooks"
    await docs.add_document(
        KnowledgeDocument(content="pod restart notes", url="notes.md", id="file-1")
    )

    found = await docs.search("restart")
    assert [match.content for match in found] == ["pod restart notes"]
    assert found[0].metadata["document_id"] == "file-1"
    assert found[0].metadata["vector_store_id"] == "dynamic-docs"
    assert await runbooks.search("restart") == []
    assert docs.document_ids() == ["file-1"]


@pytest.mark.asyncio
async def test_blank_document_is_recorded_without_embedding(
    db_path: Path, embedder: _Embedder
) -> None:
    """Empty text is listed and does not call the embedder."""
    source = _create(db_path, "docs", embedder)

    await source.add_document(
        KnowledgeDocument(content="  ", url="empty.md", id="file-1")
    )

    assert source.document_ids() == ["file-1"]
    assert embedder.documents == []


@pytest.mark.asyncio
async def test_remove_document_drops_its_chunks(
    db_path: Path, embedder: _Embedder
) -> None:
    """Deleting a document removes its chunks and leaves the other store."""
    source = _create(db_path, "docs", embedder)
    await source.add_document(
        KnowledgeDocument(content="keep me", url="keep.md", id="keep")
    )
    await source.add_document(
        KnowledgeDocument(content="drop me", url="drop.md", id="drop")
    )

    assert await source.remove_document("drop") is True
    assert source.document_ids() == ["keep"]
    contents = [match.content for match in await source.search("me")]
    assert contents == ["keep me"]
    assert await source.remove_document("missing") is False


@pytest.mark.asyncio
async def test_create_rejects_a_duplicate_vector_id(
    db_path: Path, embedder: _Embedder
) -> None:
    """A second index for the same vector id is rejected."""
    _create(db_path, "docs", embedder)
    with pytest.raises(DynamicStoreExistsError, match="dynamic-docs"):
        _create(db_path, "docs", embedder)


@pytest.mark.asyncio
async def test_rename_moves_the_index(db_path: Path, embedder: _Embedder) -> None:
    """Renaming keeps the chunks under the new vector id."""
    source = _create(db_path, "docs", embedder)
    await source.add_document(
        KnowledgeDocument(content="moved", url="moved.md", id="file-1")
    )

    await source.rename("guides")

    assert source.name == "dynamic-guides"
    with pytest.raises(KeyError, match="dynamic-docs"):
        FaissVectorStore(db_path, "dynamic-docs")
    assert [match.content for match in await source.search("moved")] == ["moved"]
    assert source.document_ids() == ["file-1"]


@pytest.mark.asyncio
async def test_failed_write_rolls_back(
    db_path: Path, embedder: _Embedder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A persist failure leaves the previous chunks searchable."""
    source = _create(db_path, "docs", embedder)
    await source.add_document(
        KnowledgeDocument(content="safe", url="safe.md", id="safe")
    )

    def _fail(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("knowledge.sources.faiss._persist_faiss_store", _fail)
    with pytest.raises(OSError, match="disk full"):
        await source.add_document(
            KnowledgeDocument(content="lost", url="lost.md", id="lost")
        )

    assert source.document_ids() == ["safe"]
    assert [match.content for match in await source.search("safe")] == ["safe"]


@pytest.mark.asyncio
async def test_reload_reads_one_index_per_vector_id(
    db_path: Path, embedder: _Embedder
) -> None:
    """Opening the same vector id again sees the index written earlier."""
    source = _create(db_path, "docs", embedder, metadata={"owner": "team"})
    await source.add_document(
        KnowledgeDocument(content="persisted", url="notes.md", id="file-1")
    )

    reloaded = FaissKnowledgeSource(
        name="dynamic-docs",
        db_path=db_path,
        vector_store_id="dynamic-docs",
        embedder=embedder,  # type: ignore[arg-type]
        embedding_settings={"dimensions": 4},
        score_threshold=0.3,
        writable=True,
    )
    assert reloaded.document_ids() == ["file-1"]
    assert reloaded.metadata == {"owner": "team"}
    assert [match.content for match in await reloaded.search("persisted")] == [
        "persisted"
    ]


@pytest.mark.asyncio
async def test_initialize_registers_existing_dynamic_stores(
    db_path: Path, embedder: _Embedder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Registry initialize loads one source per dynamic vector id."""
    _create(db_path, "docs", embedder)
    _create(db_path, "runbooks", embedder)
    monkeypatch.setattr(
        "knowledge.registry.embedder_for_model",
        lambda _model: embedder,
    )

    def _static(_cls: object, _rag: object, store: RagStore) -> _Named:
        return _Named(store.rag_id)

    monkeypatch.setattr(
        "knowledge.sources.faiss.FaissKnowledgeSource.from_rag_configuration",
        classmethod(_static),
    )
    rag = RagConfiguration(
        byok=ByokConfiguration(
            stores=[
                RagStore(
                    rag_id="ocp-docs",
                    vector_db_id="vs_ocp",
                    db_path=str(db_path.parent / "ocp.db"),
                )
            ]
        ),
        dynamic=DynamicRagConfiguration(backend="faiss", db_path=str(db_path)),
    )

    await KnowledgeSourceRegistry().initialize(rag)

    names = [source.name for source in KnowledgeSourceRegistry().list_sources()]
    assert "dynamic" not in names
    assert "dynamic-docs" in names
    assert "dynamic-runbooks" in names
    assert "ocp-docs" in names


@pytest.mark.asyncio
async def test_read_only_faiss_store_rejects_writes(
    db_path: Path, embedder: _Embedder
) -> None:
    """A BYOK-style store refuses add and remove."""
    _create(db_path, "docs", embedder)
    store = FaissVectorStore(db_path, "dynamic-docs", embedder=embedder)  # type: ignore[arg-type]

    with pytest.raises(VectorStoreReadOnlyError):
        await store.add_document(
            KnowledgeDocument(content="nope", url="nope.md", id="nope")
        )
    with pytest.raises(VectorStoreReadOnlyError):
        await store.remove_document("nope")


@pytest.mark.asyncio
async def test_pgvector_store_rejects_writes() -> None:
    """The static pgvector reader inherits the read-only document methods."""
    store = PgVectorVectorStore("vs_static")
    with pytest.raises(VectorStoreReadOnlyError):
        await store.add_document(
            KnowledgeDocument(content="nope", url="nope.md", id="nope")
        )
