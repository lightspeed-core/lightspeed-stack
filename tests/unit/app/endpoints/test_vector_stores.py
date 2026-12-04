"""Unit tests for dynamic vector-store and file handlers."""

import asyncio
import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException, Request, UploadFile, status
from pytest_mock import MockerFixture
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.endpoints.vector_stores import (
    _get_file_upload_semaphore,
    _get_vector_store_attach_semaphore,
    add_file_to_vector_store,
    create_file,
    create_vector_store,
    delete_vector_store,
    get_vector_store,
    list_vector_stores,
    update_vector_store,
)
from authentication.interface import AuthTuple
from configuration import AppConfig
from files.store import load_file
from knowledge.registry import KnowledgeSourceRegistry
from knowledge.types import KnowledgeChunk, KnowledgeDocument
from models.api.requests import (
    VectorStoreCreateRequest,
    VectorStoreFileCreateRequest,
    VectorStoreUpdateRequest,
)
from models.database.files import UploadedFile
from tests.unit.utils.auth_helpers import mock_authorization_resolvers
from utils.types import Singleton


class _Embedder:
    """Returns one fixed vector for every text."""

    async def embed_documents(
        self, documents: str | list[str], *, settings: Any = None
    ) -> Any:
        """Return a 4-d vector for each document text."""
        del settings
        texts = [documents] if isinstance(documents, str) else documents
        return _Result([[1.0, 0.0, 0.0, 0.0] for _text in texts])

    async def embed_query(self, query: str, *, settings: Any = None) -> Any:
        """Return the same vector used for documents."""
        del query, settings
        return _Result([[1.0, 0.0, 0.0, 0.0]])


class _Result:  # pylint: disable=too-few-public-methods
    """Embedding result with a public embeddings list."""

    def __init__(self, embeddings: list[list[float]]) -> None:
        """Store embeddings."""
        self.embeddings = embeddings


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


def _config(db_path: Path | None = None) -> AppConfig:
    """Load a configuration, with a FAISS dynamic store when ``db_path`` is set."""
    raw: dict[str, Any] = {
        "name": "foo",
        "service": {
            "host": "localhost",
            "port": 8080,
            "auth_enabled": False,
            "workers": 1,
            "color_log": True,
            "access_log": True,
        },
        "ogx": {
            "api_key": "xyzzy",
            "url": "http://x.y.com:1234",
            "use_as_library_client": False,
        },
        "user_data_collection": {"feedback_enabled": False},
        "customization": None,
        "authorization": {"access_rules": []},
        "authentication": {"module": "noop"},
    }
    if db_path is not None:
        raw["rag"] = {
            "dynamic": {
                "backend": "faiss",
                "db_path": str(db_path),
                "embedding_dimension": 4,
            }
        }
    loaded = AppConfig()
    loaded.init_from_dict(raw)
    return loaded


def _request(content_length: int | None = None) -> Request:
    """Build a request, optionally with a Content-Length header."""
    headers = []
    if content_length is not None:
        headers.append((b"content-length", str(content_length).encode()))
    return Request(scope={"type": "http", "headers": headers})


def _auth() -> AuthTuple:
    """Return an auth tuple accepted by the mocked resolver."""
    return ("test_user_id", "test_user", True, "test_token")


def _upload(payload: bytes, filename: str = "notes.md") -> UploadFile:
    """Build an in-memory upload."""
    return UploadFile(file=io.BytesIO(payload), filename=filename)


@pytest.fixture(name="file_database")
def file_database_fixture(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Point file storage at an in-memory service database."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    UploadedFile.metadata.create_all(engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    monkeypatch.setattr("files.store.get_session", factory)
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def _reset_runtime_state(  # pylint: disable=protected-access
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    """Drop the registry and cached semaphores between tests."""
    Singleton._instances.pop(KnowledgeSourceRegistry, None)
    _get_file_upload_semaphore.cache_clear()
    _get_vector_store_attach_semaphore.cache_clear()
    monkeypatch.setattr(
        "app.endpoints.vector_stores.embedder_for_model", lambda _model: _Embedder()
    )
    monkeypatch.setattr("knowledge.processing.chunking.chunk_document", _chunks)
    yield
    Singleton._instances.pop(KnowledgeSourceRegistry, None)
    _get_file_upload_semaphore.cache_clear()
    _get_vector_store_attach_semaphore.cache_clear()


@pytest.fixture(name="configured")
def configured_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> AppConfig:
    """Install a loaded configuration with a temporary FAISS dynamic database."""
    mock_authorization_resolvers(mocker)
    loaded = _config(tmp_path / "dynamic.db")
    monkeypatch.setattr("app.endpoints.vector_stores.configuration", loaded)
    return loaded


@pytest.mark.asyncio
async def test_create_vector_store_configuration_not_loaded(
    mocker: MockerFixture,
) -> None:
    """Creating a store fails when configuration was never loaded."""
    mock_authorization_resolvers(mocker)
    mocker.patch("app.endpoints.vector_stores.configuration", AppConfig())

    with pytest.raises(HTTPException) as error:
        await create_vector_store(
            request=_request(),
            auth=_auth(),
            body=VectorStoreCreateRequest(name="docs"),
        )

    assert error.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR


@pytest.mark.asyncio
async def test_create_vector_store_requires_dynamic_configuration(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Creating a store is unavailable when rag.dynamic is omitted."""
    mock_authorization_resolvers(mocker)
    monkeypatch.setattr("app.endpoints.vector_stores.configuration", _config())

    with pytest.raises(HTTPException) as error:
        await create_vector_store(
            request=_request(),
            auth=_auth(),
            body=VectorStoreCreateRequest(name="docs"),
        )

    assert error.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert error.value.detail["response"] == "Unable to connect to dynamic knowledge"  # type: ignore[index]


@pytest.mark.asyncio
async def test_create_vector_store_rejects_a_different_embedding(
    configured: AppConfig,
) -> None:
    """The request embedding must match rag.dynamic."""
    del configured
    with pytest.raises(HTTPException) as error:
        await create_vector_store(
            request=_request(),
            auth=_auth(),
            body=VectorStoreCreateRequest(name="docs", embedding_dimension=8),
        )

    assert error.value.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.asyncio
async def test_create_lists_and_rejects_a_duplicate_name(configured: AppConfig) -> None:
    """A created store is listed as dynamic-<name>, and a second create is 409."""
    del configured
    created = await create_vector_store(
        request=_request(),
        auth=_auth(),
        body=VectorStoreCreateRequest(
            name="docs", provider_id="ignored", metadata={"team": "docs"}
        ),
    )

    assert created.id == "dynamic-docs"
    assert created.name == "docs"
    assert created.status == "completed"
    assert created.metadata == {"team": "docs"}
    listed = await list_vector_stores(request=_request(), auth=_auth())
    assert [store.id for store in listed.data] == ["dynamic-docs"]

    with pytest.raises(HTTPException) as error:
        await create_vector_store(
            request=_request(),
            auth=_auth(),
            body=VectorStoreCreateRequest(name="docs"),
        )
    assert error.value.status_code == status.HTTP_409_CONFLICT


@pytest.mark.asyncio
async def test_get_unknown_vector_store_is_404(configured: AppConfig) -> None:
    """An id that was never created is not found."""
    del configured
    with pytest.raises(HTTPException) as error:
        await get_vector_store(
            request=_request(), vector_store_id="dynamic-missing", auth=_auth()
        )
    assert error.value.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.asyncio
async def test_update_metadata_and_rename(configured: AppConfig) -> None:
    """Expiry and metadata update in place, and a new name changes the id."""
    del configured
    await create_vector_store(
        request=_request(),
        auth=_auth(),
        body=VectorStoreCreateRequest(name="docs"),
    )

    updated = await update_vector_store(
        request=_request(),
        vector_store_id="dynamic-docs",
        auth=_auth(),
        body=VectorStoreUpdateRequest(expires_at=1893456000, metadata={"team": "sre"}),
    )
    assert updated.expires_at == 1893456000
    assert updated.metadata == {"team": "sre"}
    assert updated.id == "dynamic-docs"

    renamed = await update_vector_store(
        request=_request(),
        vector_store_id="dynamic-docs",
        auth=_auth(),
        body=VectorStoreUpdateRequest(name="runbooks"),
    )
    assert renamed.id == "dynamic-runbooks"
    assert renamed.metadata == {"team": "sre"}
    with pytest.raises(HTTPException) as error:
        await get_vector_store(
            request=_request(), vector_store_id="dynamic-docs", auth=_auth()
        )
    assert error.value.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.asyncio
async def test_delete_removes_the_store_and_keeps_the_database(
    configured: AppConfig, tmp_path: Path
) -> None:
    """Delete unregisters the store and leaves the sqlite file in place."""
    del configured
    await create_vector_store(
        request=_request(),
        auth=_auth(),
        body=VectorStoreCreateRequest(name="docs"),
    )
    db_path = tmp_path / "dynamic.db"

    deleted = await delete_vector_store(
        request=_request(), vector_store_id="dynamic-docs", auth=_auth()
    )

    assert deleted.deleted is True
    assert db_path.exists()
    missing = await delete_vector_store(
        request=_request(), vector_store_id="dynamic-docs", auth=_auth()
    )
    assert missing.deleted is False


@pytest.mark.asyncio
async def test_upload_and_attach_file(
    configured: AppConfig, file_database: None
) -> None:
    """A UTF-8 upload can be attached and then listed on the store."""
    del configured, file_database
    await create_vector_store(
        request=_request(),
        auth=_auth(),
        body=VectorStoreCreateRequest(name="docs"),
    )
    uploaded = await create_file(
        request=_request(), auth=_auth(), file=_upload(b"pod restart notes")
    )
    attached = await add_file_to_vector_store(
        request=_request(),
        vector_store_id="dynamic-docs",
        auth=_auth(),
        body=VectorStoreFileCreateRequest(file_id=uploaded.id),
    )

    assert attached.status == "completed"
    assert attached.vector_store_id == "dynamic-docs"
    stored = await get_vector_store(
        request=_request(), vector_store_id="dynamic-docs", auth=_auth()
    )
    assert stored.usage_bytes == len(b"pod restart notes")
    assert load_file(uploaded.id).filename == "notes.md"


@pytest.mark.asyncio
async def test_attach_deletes_the_file_when_configured(
    configured: AppConfig, file_database: None
) -> None:
    """delete_file_after_vector_store_attach removes the row after success."""
    del file_database
    configured.service_configuration.delete_file_after_vector_store_attach = True
    await create_vector_store(
        request=_request(),
        auth=_auth(),
        body=VectorStoreCreateRequest(name="docs"),
    )
    uploaded = await create_file(
        request=_request(), auth=_auth(), file=_upload(b"keep the index")
    )

    await add_file_to_vector_store(
        request=_request(),
        vector_store_id="dynamic-docs",
        auth=_auth(),
        body=VectorStoreFileCreateRequest(file_id=uploaded.id),
    )

    with pytest.raises(Exception, match="was not found"):
        load_file(uploaded.id)


@pytest.mark.asyncio
async def test_failed_attach_keeps_the_file(
    configured: AppConfig, file_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed attach leaves the uploaded file in the service database."""
    del configured, file_database

    async def _fail(_self: Any, _document: KnowledgeDocument) -> None:
        raise RuntimeError("index write failed")

    monkeypatch.setattr(
        "knowledge.sources.faiss.FaissKnowledgeSource.add_document", _fail
    )
    await create_vector_store(
        request=_request(),
        auth=_auth(),
        body=VectorStoreCreateRequest(name="docs"),
    )
    uploaded = await create_file(
        request=_request(), auth=_auth(), file=_upload(b"still here")
    )

    with pytest.raises(RuntimeError, match="index write failed"):
        await add_file_to_vector_store(
            request=_request(),
            vector_store_id="dynamic-docs",
            auth=_auth(),
            body=VectorStoreFileCreateRequest(file_id=uploaded.id),
        )

    assert load_file(uploaded.id).content == b"still here"


@pytest.mark.asyncio
async def test_upload_rejects_non_text(
    configured: AppConfig, file_database: None
) -> None:
    """Bytes that are not UTF-8 text are rejected."""
    del configured, file_database
    with pytest.raises(HTTPException) as error:
        await create_file(request=_request(), auth=_auth(), file=_upload(b"\xff\xfe"))
    assert error.value.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.asyncio
async def test_upload_rejects_a_file_over_the_size_limit(
    configured: AppConfig,
) -> None:
    """Content-Length above the upload limit returns 413."""
    del configured
    with pytest.raises(HTTPException) as error:
        await create_file(
            request=_request(content_length=10**12),
            auth=_auth(),
            file=_upload(b"tiny"),
        )
    assert error.value.status_code == status.HTTP_413_CONTENT_TOO_LARGE


@pytest.mark.asyncio
async def test_upload_returns_429_when_the_semaphore_is_full(
    configured: AppConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full upload semaphore rejects the request."""
    del configured
    monkeypatch.setattr(
        "app.endpoints.vector_stores._get_file_upload_semaphore",
        lambda: asyncio.Semaphore(0),
    )

    with pytest.raises(HTTPException) as error:
        await create_file(request=_request(), auth=_auth(), file=_upload(b"notes"))

    assert error.value.status_code == status.HTTP_429_TOO_MANY_REQUESTS


@pytest.mark.asyncio
async def test_attach_unknown_file_is_404(
    configured: AppConfig, file_database: None
) -> None:
    """Attaching a file id that was never uploaded returns 404."""
    del configured, file_database
    await create_vector_store(
        request=_request(),
        auth=_auth(),
        body=VectorStoreCreateRequest(name="docs"),
    )

    with pytest.raises(HTTPException) as error:
        await add_file_to_vector_store(
            request=_request(),
            vector_store_id="dynamic-docs",
            auth=_auth(),
            body=VectorStoreFileCreateRequest(file_id="file-missing"),
        )

    assert error.value.status_code == status.HTTP_404_NOT_FOUND
