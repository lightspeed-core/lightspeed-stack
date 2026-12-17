"""Unit tests for the knowledge-backed /rags REST API endpoints."""

from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import HTTPException, Request, status
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from pytest_mock import MockerFixture

from app.endpoints.rags_v1 import (
    get_rag_endpoint_handler,
    rags_endpoint_handler,
)
from configuration import AppConfig
from knowledge.errors import KnowledgeSourceNotFoundError
from knowledge.sources.base import KnowledgeSource
from knowledge.types import (
    KnowledgeMatch,
    KnowledgeReadiness,
    KnowledgeReadinessStatus,
)
from tests.unit.utils.auth_helpers import mock_authorization_resolvers

if TYPE_CHECKING:
    from authentication.interface import AuthTuple


class StubKnowledgeSource(KnowledgeSource):
    """Knowledge source whose readiness is fixed for a test."""

    def __init__(
        self, name: str, readiness_status: KnowledgeReadinessStatus = "ready"
    ) -> None:
        """Register a named source with a fixed readiness code.

        Args:
            name: Knowledge source name.
            readiness_status: Code returned by ``readiness``.

        """
        super().__init__(name=name)
        self._readiness_status: KnowledgeReadinessStatus = readiness_status

    async def search(self, prompt: str) -> list[KnowledgeMatch]:
        """Return no matches.

        Args:
            prompt: Unused query text.

        Returns:
            An empty match list.

        """
        _ = prompt
        return []

    async def readiness(self) -> KnowledgeReadiness:
        """Return the readiness configured for this stub.

        Returns:
            Readiness with the stub status and a fixed message.

        """
        return KnowledgeReadiness(status=self._readiness_status, message="stub")


def _patch_registry(mocker: MockerFixture, *sources: KnowledgeSource) -> Any:
    """Replace the knowledge source registry with the given sources.

    Args:
        mocker: Pytest mocker.
        sources: Sources the registry should expose, in list order.

    Returns:
        The registry mock.

    """
    by_name = {source.name: source for source in sources}
    registry = mocker.Mock()
    registry.list_sources.return_value = list(sources)
    registry.find_source.side_effect = by_name.get

    def get_source(name: str) -> KnowledgeSource:
        source = by_name.get(name)
        if source is None:
            raise KnowledgeSourceNotFoundError(name)
        return source

    registry.get_source.side_effect = get_source
    mocker.patch("app.endpoints.rags_v1.KnowledgeSourceRegistry", return_value=registry)
    return registry


def _make_byok_config(tmp_path: Path) -> AppConfig:
    """Create an AppConfig with two BYOK RAG entries.

    Args:
        tmp_path: Directory used for the FAISS database path.

    Returns:
        A loaded application configuration.

    """
    db_file = tmp_path / "test.db"
    db_file.touch()
    cfg = AppConfig()
    cfg.init_from_dict(
        {
            "name": "test",
            "service": {"host": "localhost", "port": 8080},
            "ogx": {
                "api_key": "test-key",
                "url": "http://test.com:1234",
                "use_as_library_client": False,
            },
            "user_data_collection": {},
            "authentication": {"module": "noop"},
            "authorization": {"access_rules": []},
            "rag": {
                "byok": {
                    "stores": [
                        {
                            "rag_id": "ocp-4.18-docs",
                            "backend": "faiss",
                            "embedding_model": "all-MiniLM-L6-v2",
                            "embedding_dimension": 384,
                            "vector_db_id": "vs_abc123",
                            "db_path": str(db_file),
                        },
                    ],
                },
            },
        }
    )
    return cfg


@pytest.mark.asyncio
async def test_rags_endpoint_configuration_not_loaded(
    mocker: MockerFixture,
) -> None:
    """Test that /rags raises HTTP 500 when configuration is not loaded."""
    mock_authorization_resolvers(mocker)
    mock_config = AppConfig()
    mock_config._configuration = None  # pylint: disable=protected-access
    mocker.patch("app.endpoints.rags_v1.configuration", mock_config)
    request = Request(scope={"type": "http"})
    auth: AuthTuple = ("test_user_id", "test_user", True, "test_token")

    with pytest.raises(HTTPException) as exc_info:
        await rags_endpoint_handler(request=request, auth=auth)
    assert exc_info.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR


@pytest.mark.asyncio
async def test_rags_endpoint_lists_registered_sources(
    mocker: MockerFixture, minimal_config: AppConfig
) -> None:
    """Test that /rags returns knowledge source names in registry order."""
    mocker.patch("app.endpoints.rags_v1.configuration", minimal_config)
    _patch_registry(
        mocker,
        StubKnowledgeSource("ocp-docs"),
        StubKnowledgeSource("okp"),
    )
    request = Request(scope={"type": "http"})
    auth: AuthTuple = ("test_user_id", "test_user", True, "test_token")

    response = await rags_endpoint_handler(request=request, auth=auth)

    assert response.rags == ["ocp-docs", "okp"]


@pytest.mark.asyncio
async def test_rag_info_endpoint_configuration_not_loaded(
    mocker: MockerFixture,
) -> None:
    """Test that /rags/{rag_id} raises HTTP 500 when configuration is not loaded."""
    mock_authorization_resolvers(mocker)
    mock_config = AppConfig()
    mock_config._configuration = None  # pylint: disable=protected-access
    mocker.patch("app.endpoints.rags_v1.configuration", mock_config)
    request = Request(scope={"type": "http"})
    auth: AuthTuple = ("test_user_id", "test_user", True, "test_token")

    with pytest.raises(HTTPException) as exc_info:
        await get_rag_endpoint_handler(request=request, auth=auth, rag_id="xyzzy")
    assert exc_info.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR


@pytest.mark.asyncio
async def test_rag_info_endpoint_not_found(
    mocker: MockerFixture, minimal_config: AppConfig
) -> None:
    """Test that /rags/{rag_id} returns HTTP 404 for an unknown source."""
    mocker.patch("app.endpoints.rags_v1.configuration", minimal_config)
    _patch_registry(mocker)
    request = Request(scope={"type": "http"})
    auth: AuthTuple = ("test_user_id", "test_user", True, "test_token")

    with pytest.raises(HTTPException) as exc_info:
        await get_rag_endpoint_handler(request=request, auth=auth, rag_id="xyzzy")
    assert exc_info.value.status_code == status.HTTP_404_NOT_FOUND
    detail = exc_info.value.detail
    assert isinstance(detail, dict)
    assert "Rag not found" in detail["response"]


@pytest.mark.asyncio
async def test_rag_info_endpoint_reports_ready_source(
    mocker: MockerFixture, minimal_config: AppConfig
) -> None:
    """Test that a ready knowledge source reports its readiness status."""
    mocker.patch("app.endpoints.rags_v1.configuration", minimal_config)
    _patch_registry(mocker, StubKnowledgeSource("ocp-docs"))
    request = Request(scope={"type": "http"})
    auth: AuthTuple = ("test_user_id", "test_user", True, "test_token")

    response = await get_rag_endpoint_handler(
        request=request, auth=auth, rag_id="ocp-docs"
    )

    assert response.id == "ocp-docs"
    assert response.name == "ocp-docs"
    assert response.object == "vector_store"
    assert response.status == "ready"
    assert response.created_at == 0
    assert response.usage_bytes == 0
    assert response.last_active_at is None
    assert response.expires_at is None


@pytest.mark.asyncio
async def test_rag_info_endpoint_reports_unavailable_source(
    mocker: MockerFixture, minimal_config: AppConfig
) -> None:
    """Test that a source that is not ready reports that readiness status."""
    mocker.patch("app.endpoints.rags_v1.configuration", minimal_config)
    _patch_registry(mocker, StubKnowledgeSource("okp", readiness_status="not_ready"))
    request = Request(scope={"type": "http"})
    auth: AuthTuple = ("test_user_id", "test_user", True, "test_token")

    response = await get_rag_endpoint_handler(request=request, auth=auth, rag_id="okp")

    assert response.status == "not_ready"


@pytest.mark.asyncio
async def test_rag_info_endpoint_accepts_vector_db_id(
    mocker: MockerFixture, tmp_path: Path
) -> None:
    """Test that a configured vector store id resolves to its rag id."""
    mocker.patch("app.endpoints.rags_v1.configuration", _make_byok_config(tmp_path))
    _patch_registry(mocker, StubKnowledgeSource("ocp-4.18-docs"))
    request = Request(scope={"type": "http"})
    auth: AuthTuple = ("test_user_id", "test_user", True, "test_token")

    response = await get_rag_endpoint_handler(
        request=request, auth=auth, rag_id="vs_abc123"
    )

    assert response.id == "ocp-4.18-docs"
    assert response.status == "ready"


class TestRagsV1EndpointOtel:
    """OTEL instrumentation tests for the knowledge-backed /rags endpoints."""

    @pytest.mark.asyncio
    async def test_list_emits_span_with_count(
        self,
        mocker: MockerFixture,
        minimal_config: AppConfig,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that a successful /rags list emits a span with rags.count."""
        tracer, exporter = otel
        mocker.patch("app.endpoints.rags_v1.tracer", tracer)
        mocker.patch("app.endpoints.rags_v1.configuration", minimal_config)
        _patch_registry(
            mocker,
            StubKnowledgeSource("ocp-docs"),
            StubKnowledgeSource("okp"),
        )
        request = Request(scope={"type": "http"})
        auth: AuthTuple = ("uid", "uname", True, "tok")

        await rags_endpoint_handler(request=request, auth=auth)

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        span = spans[0]
        assert span.name == "rags.list"
        assert span.attributes is not None
        assert span.attributes["rags.count"] == 2

    @pytest.mark.asyncio
    async def test_get_emits_span_with_found(
        self,
        mocker: MockerFixture,
        minimal_config: AppConfig,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Test that /rags/{rag_id} emits a span with rags.found on success."""
        tracer, exporter = otel
        mocker.patch("app.endpoints.rags_v1.tracer", tracer)
        mocker.patch("app.endpoints.rags_v1.configuration", minimal_config)
        _patch_registry(mocker, StubKnowledgeSource("ocp-docs"))
        request = Request(scope={"type": "http"})
        auth: AuthTuple = ("uid", "uname", True, "tok")

        await get_rag_endpoint_handler(request=request, auth=auth, rag_id="ocp-docs")

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        span = spans[0]
        assert span.name == "rags.get"
        assert span.attributes is not None
        assert span.attributes["rags.found"] is True
