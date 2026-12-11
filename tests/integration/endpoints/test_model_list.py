"""Integration tests for the registry-backed /v1/models endpoint."""

from collections.abc import Generator
from typing import Any, Optional

import pytest
from fastapi import Request, status
from fastapi.testclient import TestClient
from pytest_mock import MockerFixture

from app.endpoints.models_registry import models_endpoint_handler
from authentication.interface import AuthTuple
from models.common import CatalogModel
from providers.inference.catalog import CatalogModel as InternalCatalogModel
from providers.inference.types import ModelType
from tests.integration.conftest import TEST_PROVIDER

CACHED_LLM = InternalCatalogModel(
    name="test-model-1",
    provider_model_id="test-model-1-id",
    model_type="llm",
    metadata={"context_window": 128000},
)
CACHED_EMBEDDING = InternalCatalogModel(
    name="test-model-2",
    provider_model_id="test-model-2-id",
    model_type="embedding",
)

EXPECTED_LLM = CatalogModel(
    identifier="test-model-1",
    metadata={"context_window": 128000},
    api_model_type="llm",
    provider_id=TEST_PROVIDER,
    provider_resource_id="test-model-1-id",
    model_type="llm",
)
EXPECTED_EMBEDDING = CatalogModel(
    identifier="test-model-2",
    metadata={},
    api_model_type="embedding",
    provider_id=TEST_PROVIDER,
    provider_resource_id="test-model-2-id",
    model_type="embedding",
)


@pytest.fixture(name="mock_provider_registry")
def mock_provider_registry_fixture(
    mocker: MockerFixture,
) -> Generator[Any, None, None]:
    """Stub ProviderRegistry with cached catalog rows (no OGX or vendor calls).

    Parameters:
        mocker: Fixture used to patch ProviderRegistry in the endpoint module.

    """
    cached_rows = [CACHED_LLM, CACHED_EMBEDDING]

    def list_catalog_models(
        model_type: Optional[ModelType] = None,
    ) -> list[InternalCatalogModel]:
        if model_type is None:
            return list(cached_rows)
        return [row for row in cached_rows if row.model_type == model_type]

    provider = mocker.Mock(provider_id=TEST_PROVIDER)
    provider.list_catalog_models.side_effect = list_catalog_models
    registry = mocker.Mock(list_providers=mocker.Mock(return_value=[provider]))
    mocker.patch(
        "app.endpoints.models_registry.ProviderRegistry",
        return_value=registry,
    )
    yield registry


@pytest.mark.asyncio
@pytest.mark.usefixtures("test_config", "mock_provider_registry")
@pytest.mark.parametrize(
    ("model_type", "expected_models"),
    [
        pytest.param(
            None,
            [EXPECTED_LLM, EXPECTED_EMBEDDING],
            id="no_filter_returns_all_models",
        ),
        pytest.param(
            "llm",
            [EXPECTED_LLM],
            id="filter_llm_returns_llm_model",
        ),
        pytest.param(
            "embedding",
            [EXPECTED_EMBEDDING],
            id="filter_embedding_returns_embedding_model",
        ),
        pytest.param(
            "rerank",
            [],
            id="filter_rerank_returns_empty_when_none_cached",
        ),
    ],
)
async def test_models_list_with_filter(
    model_type: Optional[ModelType],
    expected_models: list[CatalogModel],
    test_request: Request,
    test_auth: AuthTuple,
) -> None:
    """Filter cached catalog rows by optional model_type.

    Parameters:
        model_type: Query filter forwarded to the registry, or None for all rows.
        expected_models: Full /v1/models payload expected for that filter.
        test_request: FastAPI request required by the handler signature.
        test_auth: Noop authentication tuple.

    """
    response = await models_endpoint_handler(
        request=test_request,
        auth=test_auth,
        model_type=model_type,
    )

    assert response.models == expected_models


@pytest.mark.usefixtures("test_config")
def test_models_list_rejects_unknown_model_type(
    mock_provider_registry: Any,
    integration_http_client: TestClient,
) -> None:
    """Unknown model_type query values are rejected with HTTP 422.

    FastAPI validates the query enum before the handler runs, so an invalid
    filter never reaches the registry cache.

    Parameters:
        mock_provider_registry: Registry stub used to assert the catalog is
            not read when validation fails.
        integration_http_client: Client for the real application.

    """
    response = integration_http_client.get("/v1/models", params={"model_type": "xyzzy"})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    details = response.json()["detail"]
    assert any(item.get("loc") == ["query", "model_type"] for item in details)
    assert any(item.get("input") == "xyzzy" for item in details)
    mock_provider_registry.list_providers.assert_not_called()
