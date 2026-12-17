"""Unit tests for the registry-backed /models endpoint."""

from typing import Optional, cast

import pytest
from fastapi import HTTPException, Request, status
from fastapi.routing import APIRoute
from pytest_mock import MockerFixture

from app.endpoints.models_registry import models_endpoint_handler, router
from authentication.interface import AuthTuple
from configuration import AppConfig
from providers.inference.catalog import CatalogModel as InternalCatalogModel
from providers.inference.types import ModelType
from tests.unit.providers.inference._helpers import (
    FakeInferenceProvider,
    make_fake_provider,
)
from tests.unit.utils.auth_helpers import mock_authorization_resolvers

MOCK_AUTH: AuthTuple = ("test_user_id", "test_user", True, "test_token")
MOCK_REQUEST = Request(scope={"type": "http"})


def _load_endpoint_config(mocker: MockerFixture) -> AppConfig:
    """Patch the endpoint module with a minimal loaded AppConfig."""
    cfg = AppConfig()
    cfg.init_from_dict(
        {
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
    )
    mocker.patch("app.endpoints.models_registry.configuration", cfg)
    return cfg


def _cached_providers() -> list[FakeInferenceProvider]:
    """Two providers with llm and embedding rows for listing/filter tests."""
    return [
        make_fake_provider(
            "openai",
            [
                InternalCatalogModel(
                    name="chat",
                    provider_model_id="gpt-4o-mini",
                    model_type="llm",
                    metadata={"context_window": 128000},
                ),
                InternalCatalogModel(
                    name="embed-a",
                    provider_model_id="text-embedding-3-small",
                    model_type="embedding",
                ),
            ],
        ),
        make_fake_provider(
            "vllm",
            [
                InternalCatalogModel(
                    name="embed-b",
                    provider_model_id="nomic-embed",
                    model_type="embedding",
                ),
                InternalCatalogModel(
                    name="local-chat",
                    provider_model_id="granite-3.3-8b",
                    model_type="llm",
                ),
            ],
        ),
    ]


def _patch_registry(
    mocker: MockerFixture, providers: list[FakeInferenceProvider]
) -> None:
    """Point ProviderRegistry at fake providers with cached catalog rows."""
    mocker.patch(
        "app.endpoints.models_registry.ProviderRegistry",
        return_value=mocker.Mock(list_providers=mocker.Mock(return_value=providers)),
    )


@pytest.mark.asyncio
async def test_configuration_not_loaded(mocker: MockerFixture) -> None:
    """Missing configuration yields HTTP 500 before registry access."""
    mock_authorization_resolvers(mocker)
    mocker.patch("app.endpoints.models_registry.configuration", AppConfig())

    with pytest.raises(HTTPException) as exc_info:
        await models_endpoint_handler(
            request=MOCK_REQUEST,
            auth=MOCK_AUTH,
            model_type=None,
        )

    assert exc_info.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
    detail = cast(dict[str, str], exc_info.value.detail)
    assert detail["response"] == "Configuration is not loaded"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model_type", "expected"),
    [
        (
            None,
            [
                ("chat", "openai"),
                ("embed-a", "openai"),
                ("embed-b", "vllm"),
                ("local-chat", "vllm"),
            ],
        ),
        ("llm", [("chat", "openai"), ("local-chat", "vllm")]),
        ("embedding", [("embed-a", "openai"), ("embed-b", "vllm")]),
    ],
    ids=["all", "llm", "embedding"],
)
async def test_lists_cached_catalog_rows(
    mocker: MockerFixture,
    model_type: Optional[ModelType],
    expected: list[tuple[str, str]],
) -> None:
    """Handler maps cached rows across providers; optional model_type filters."""
    mock_authorization_resolvers(mocker)
    _load_endpoint_config(mocker)
    _patch_registry(mocker, _cached_providers())

    response = await models_endpoint_handler(
        request=MOCK_REQUEST,
        auth=MOCK_AUTH,
        model_type=model_type,
    )

    assert [
        (model.identifier, model.provider_id) for model in response.models
    ] == expected

    if model_type in (None, "llm"):
        chat = next(model for model in response.models if model.identifier == "chat")
        assert chat.provider_resource_id == "gpt-4o-mini"
        assert chat.api_model_type == "llm"
        assert chat.type == "model"
        if model_type is None:
            assert chat.metadata["context_window"] == 128000


def test_router_registers_get_models_for_later_switch() -> None:
    """Disconnected router keeps GET /models ready for include_router swap."""
    api_routes = [route for route in router.routes if isinstance(route, APIRoute)]
    assert any(
        route.path == "/models" and route.methods is not None and "GET" in route.methods
        for route in api_routes
    )
