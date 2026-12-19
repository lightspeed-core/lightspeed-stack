"""Unit tests for FastAPI lifespan wiring of the inference provider registry."""

from collections.abc import Generator
from pathlib import Path
from typing import Any

import httpx2
import pytest
import yaml
from fastapi import FastAPI
from openai import APIConnectionError
from pytest_mock import MockerFixture

from app.main import lifespan
from knowledge.registry import KnowledgeSourceRegistry
from providers.inference.errors import (
    DefaultModelNotAvailableError,
    ModelDiscoveryError,
)
from providers.inference.registry import ProviderRegistry
from utils.types import Singleton


@pytest.fixture(autouse=True)
def _reset_provider_registry() -> Generator[None, None, None]:
    """Reset the singleton registry between startup unit tests."""
    # pylint: disable=protected-access
    Singleton._instances.pop(ProviderRegistry, None)
    Singleton._instances.pop(KnowledgeSourceRegistry, None)

    yield

    Singleton._instances.pop(ProviderRegistry, None)
    Singleton._instances.pop(KnowledgeSourceRegistry, None)
    # pylint: enable=protected-access


def _write_config(
    tmp_path: Path,
    *,
    inference: dict[str, Any],
    rag: dict[str, Any] | None = None,
) -> Path:
    """Write a minimal LCS config with the given inference and RAG sections."""
    config_path = tmp_path / "lightspeed-stack.yaml"
    payload: dict[str, Any] = {
        "name": "lifespan-test",
        "service": {
            "host": "localhost",
            "port": 8080,
            "auth_enabled": False,
            "workers": 1,
            "color_log": True,
            "access_log": True,
        },
        "ogx": {
            "use_as_library_client": False,
            "url": "http://localhost:8321",
            "api_key": "xyzzy",
        },
        "user_data_collection": {"feedback_enabled": False},
        "mcp_servers": [],
        "inference": inference,
    }
    if rag is not None:
        payload["rag"] = rag
    config_path.write_text(yaml.dump(payload), encoding="utf-8")
    return config_path


def _openai_provider_entry(*, skip_model_discovery: bool) -> dict[str, Any]:
    """Build an OpenAI inference.providers[] entry for lifespan configs."""
    return {
        "type": "openai",
        "id": "openai",
        "skip_model_discovery": skip_model_discovery,
        "allowed_models": [
            {
                "name": "chat",
                "provider_model_id": "gpt-4o-mini",
                "model_type": "llm",
            }
        ],
        "config": {
            "api_key": "test-key",
            "base_url": "https://example.test/v1",
        },
    }


def _patch_lifespan_foreign_dependencies(mocker: MockerFixture) -> None:
    """Mock foreign startup dependencies outside the inference registry."""
    mocker.patch("app.main.initialize_sentry")
    mocker.patch("app.main.initialize_pyroscope")
    mock_holder = mocker.patch("app.main.AsyncOgxClientHolder")
    mock_holder_instance = mock_holder.return_value
    mock_holder_instance.load = mocker.AsyncMock()
    mock_holder_instance.get_client.return_value = mocker.AsyncMock()
    mocker.patch(
        "app.main.check_ogx_version",
        new=mocker.AsyncMock(return_value="0.2.22"),
    )
    mocker.patch("app.main.setup_model_metrics", new=mocker.AsyncMock())
    mocker.patch("app.main.initialize_database")
    mocker.patch("app.main.create_tables")
    mocker.patch("app.main.get_engine")
    mocker.patch(
        "app.main.shutdown_background_topic_summary_tasks",
        new=mocker.AsyncMock(),
    )
    mocker.patch("app.main.A2AStorageFactory.cleanup", new=mocker.AsyncMock())
    mocker.patch("app.main.sentry_sdk.flush")


@pytest.mark.asyncio
async def test_lifespan_initializes_knowledge_source_registry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    """Successful startup initializes the knowledge source registry from RAG config."""
    monkeypatch.setenv(
        "LIGHTSPEED_STACK_CONFIG_PATH",
        str(
            _write_config(
                tmp_path,
                inference={
                    "providers": [
                        _openai_provider_entry(skip_model_discovery=True),
                    ]
                },
            )
        ),
    )
    _patch_lifespan_foreign_dependencies(mocker)
    mock_knowledge_registry = mocker.patch("app.main.KnowledgeSourceRegistry")
    mock_instance = mock_knowledge_registry.return_value
    mock_instance.initialize = mocker.AsyncMock()

    async with lifespan(FastAPI()):
        mock_instance.initialize.assert_awaited_once()


@pytest.mark.asyncio
async def test_lifespan_initializes_inference_registry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    """Successful startup initializes the registry from inference.providers[]."""
    monkeypatch.setenv(
        "LIGHTSPEED_STACK_CONFIG_PATH",
        str(
            _write_config(
                tmp_path,
                inference={
                    "providers": [
                        _openai_provider_entry(skip_model_discovery=True),
                    ]
                },
            )
        ),
    )
    _patch_lifespan_foreign_dependencies(mocker)

    async with lifespan(FastAPI()):
        registry = ProviderRegistry()
        assert [provider.provider_id for provider in registry.list_providers()] == [
            "openai"
        ]
        assert [model.name for model in registry.list_models()] == ["chat"]


@pytest.mark.asyncio
async def test_lifespan_registers_configured_knowledge_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    """Startup registers BYOK knowledge sources from the RAG configuration."""
    mocker.patch("knowledge.sources.faiss.FaissVectorStore")
    monkeypatch.setenv(
        "LIGHTSPEED_STACK_CONFIG_PATH",
        str(
            _write_config(
                tmp_path,
                inference={
                    "providers": [
                        _openai_provider_entry(skip_model_discovery=True),
                    ]
                },
                rag={
                    "byok": {
                        "stores": [
                            {
                                "rag_id": "ocp-docs",
                                "backend": "faiss",
                                "vector_db_id": "vs_ocp",
                                "db_path": "/tmp/ocp.db",
                            }
                        ]
                    }
                },
            )
        ),
    )
    _patch_lifespan_foreign_dependencies(mocker)

    async with lifespan(FastAPI()):
        assert [source.name for source in KnowledgeSourceRegistry().list_sources()] == [
            "ocp-docs"
        ]


@pytest.mark.asyncio
async def test_lifespan_propagates_model_discovery_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    """OpenAI models.list failure becomes ModelDiscoveryError and aborts startup."""
    monkeypatch.setenv(
        "LIGHTSPEED_STACK_CONFIG_PATH",
        str(
            _write_config(
                tmp_path,
                inference={
                    "providers": [
                        _openai_provider_entry(skip_model_discovery=False),
                    ]
                },
            )
        ),
    )
    _patch_lifespan_foreign_dependencies(mocker)
    mocker.patch(
        "openai.resources.models.AsyncModels.list",
        new=mocker.AsyncMock(
            side_effect=APIConnectionError(
                message="connection failed",
                request=httpx2.Request("GET", "https://example.test/v1/models"),
            )
        ),
    )

    with pytest.raises(ModelDiscoveryError) as exc_info:
        async with lifespan(FastAPI()):
            pass

    assert exc_info.value.provider_id == "openai"
    assert ProviderRegistry().list_providers() == []


@pytest.mark.asyncio
async def test_lifespan_validates_default_model_exists(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    """Startup succeeds when configured default model exists in registry."""
    monkeypatch.setenv(
        "LIGHTSPEED_STACK_CONFIG_PATH",
        str(
            _write_config(
                tmp_path,
                inference={
                    "default_provider": "openai",
                    "default_model": "chat",
                    "providers": [
                        _openai_provider_entry(skip_model_discovery=True),
                    ],
                },
            )
        ),
    )
    _patch_lifespan_foreign_dependencies(mocker)

    async with lifespan(FastAPI()):
        registry = ProviderRegistry()
        assert [model.name for model in registry.list_models()] == ["chat"]


@pytest.mark.asyncio
async def test_lifespan_aborts_when_default_model_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    """Startup aborts when configured default model is missing from registry."""
    monkeypatch.setenv(
        "LIGHTSPEED_STACK_CONFIG_PATH",
        str(
            _write_config(
                tmp_path,
                inference={
                    "default_provider": "openai",
                    "default_model": "nonexistent",
                    "providers": [
                        _openai_provider_entry(skip_model_discovery=True),
                    ],
                },
            )
        ),
    )
    _patch_lifespan_foreign_dependencies(mocker)

    with pytest.raises(DefaultModelNotAvailableError) as exc_info:
        async with lifespan(FastAPI()):
            pass

    assert exc_info.value.provider_id == "openai"
    assert exc_info.value.model_id == "nonexistent"


@pytest.mark.asyncio
async def test_lifespan_aborts_when_default_provider_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    """Startup aborts when configured default provider is not in registry."""
    monkeypatch.setenv(
        "LIGHTSPEED_STACK_CONFIG_PATH",
        str(
            _write_config(
                tmp_path,
                inference={
                    "default_provider": "nonexistent-provider",
                    "default_model": "chat",
                    "providers": [
                        _openai_provider_entry(skip_model_discovery=True),
                    ],
                },
            )
        ),
    )
    _patch_lifespan_foreign_dependencies(mocker)

    with pytest.raises(DefaultModelNotAvailableError) as exc_info:
        async with lifespan(FastAPI()):
            pass

    assert exc_info.value.provider_id == "nonexistent-provider"
    assert exc_info.value.model_id == "chat"


@pytest.mark.asyncio
async def test_lifespan_skips_default_model_check_when_not_configured(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    """Startup succeeds when no default model is configured."""
    monkeypatch.setenv(
        "LIGHTSPEED_STACK_CONFIG_PATH",
        str(
            _write_config(
                tmp_path,
                inference={
                    "providers": [
                        _openai_provider_entry(skip_model_discovery=True),
                    ],
                },
            )
        ),
    )
    _patch_lifespan_foreign_dependencies(mocker)

    async with lifespan(FastAPI()):
        registry = ProviderRegistry()
        assert len(registry.list_providers()) == 1


@pytest.mark.asyncio
async def test_lifespan_aborts_when_default_set_but_no_providers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    """Startup aborts when defaults are configured but no providers exist.

    When ``inference.providers`` is empty the registry is empty.  If a
    default provider/model pair is configured, the validation gate must
    reject the startup because the pair cannot be found in the registry.
    """
    monkeypatch.setenv(
        "LIGHTSPEED_STACK_CONFIG_PATH",
        str(
            _write_config(
                tmp_path,
                inference={
                    "default_provider": "openai",
                    "default_model": "gpt-5.6-luna",
                },
            )
        ),
    )
    _patch_lifespan_foreign_dependencies(mocker)

    with pytest.raises(DefaultModelNotAvailableError) as exc_info:
        async with lifespan(FastAPI()):
            pass

    assert exc_info.value.provider_id == "openai"
    assert exc_info.value.model_id == "gpt-5.6-luna"
