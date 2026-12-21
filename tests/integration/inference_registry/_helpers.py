"""Shared helpers for inference registry startup integration tests."""

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qsl

import httpx2
import yaml
from botocore.exceptions import ClientError
from openai import APIConnectionError
from pytest_mock import MockerFixture

from configuration import configuration
from providers.inference.types import ProviderType

# Shared logical allow-list / discovery fixtures (not provider-realistic ids).
CHAT = {
    "name": "chat",
    "provider_model_id": "chat-id",
    "model_type": "llm",
}
EMBED = {
    "name": "embed",
    "provider_model_id": "embed-id",
    "model_type": "embedding",
}
RERANK = {
    "name": "rerank",
    "provider_model_id": "rerank-id",
    "model_type": "rerank",
}
MISSING = {
    "name": "missing",
    "provider_model_id": "not-discovered",
    "model_type": "llm",
}
DROPPED_LLM = {
    "name": "dropped",
    "provider_model_id": "dropped-id",
    "model_type": "llm",
}
EXTRA_DISCOVERED_ID = "extra-id"
BEDROCK_PROFILE = {
    "name": "profile",
    "provider_model_id": "profile-id",
    "model_type": "llm",
}
BEDROCK_FOUNDATION_ID = "foundation-id"
BEDROCK_UNSUPPORTED_ID = "image-id"

_SKIP_CONFIGS: dict[ProviderType, dict[str, Any]] = {
    "openai": {"api_key": "test-key", "base_url": "https://api.openai.com/v1"},
    "azure": {
        "api_key": "test-key",
        "base_url": "https://example.openai.azure.com",
        "api_version": "2024-12-01-preview",
    },
    "vertexai": {"project": "test-project", "location": "us-central1"},
    "bedrock": {"region": "us-east-1", "api_key": "test-bearer-token"},
    "watsonx": {
        "api_key": "test-key",
        "project_id": "test-project",
        "base_url": "https://us-south.ml.cloud.ibm.com",
    },
    "vllm": {"base_url": "http://localhost:8000/v1", "api_key": "unused"},
    "sentence_transformers": {"device": "cpu"},
}

PROVIDER_SKIP_DISCOVERY_ENTRIES: dict[ProviderType, dict[str, Any]] = {
    provider_type: {
        "type": provider_type,
        "id": provider_type,
        "skip_model_discovery": True,
        "allowed_models": (
            [EMBED, RERANK] if provider_type == "sentence_transformers" else [CHAT]
        ),
        "config": config,
    }
    for provider_type, config in _SKIP_CONFIGS.items()
}


def write_config(tmp_path: Path, *, inference: dict[str, Any]) -> Path:
    """Write a minimal LCS config with the given inference section."""
    config_path = tmp_path / "lightspeed-stack.yaml"
    payload: dict[str, Any] = {
        "name": "registry-startup-test",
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
        "rag": {
            "retrieval": {
                "inline": {"sources": [], "reranker": None},
                "tool": {"sources": []},
            },
        },
        "inference": inference,
    }
    config_path.write_text(yaml.dump(payload), encoding="utf-8")
    return config_path


def load_inference(tmp_path: Path, providers: list[dict[str, Any]]) -> None:
    """Write and load an LCS config whose inference.providers is ``providers``."""
    configuration.load_configuration(
        str(write_config(tmp_path, inference={"providers": providers}))
    )


def provider_entry(
    provider_type: ProviderType,
    *,
    skip_model_discovery: bool = True,
    allowed_models: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Shallow-copy a skip-discovery fixture entry with optional overrides."""
    entry = {**PROVIDER_SKIP_DISCOVERY_ENTRIES[provider_type]}
    entry["skip_model_discovery"] = skip_model_discovery
    if allowed_models is not None:
        entry["allowed_models"] = allowed_models
    return entry


def mock_openai_models_list(
    mocker: MockerFixture,
    *model_ids: str,
    side_effect: Optional[Exception] = None,
) -> Any:
    """Mock the foreign OpenAI ``models.list`` API used during discovery."""
    if side_effect is not None:
        return mocker.patch(
            "openai.resources.models.AsyncModels.list",
            new=mocker.AsyncMock(side_effect=side_effect),
        )

    response = mocker.MagicMock()
    response.data = [mocker.MagicMock(id=model_id) for model_id in model_ids]
    return mocker.patch(
        "openai.resources.models.AsyncModels.list",
        new=mocker.AsyncMock(return_value=response),
    )


def openai_connection_error() -> APIConnectionError:
    """Return a realistic OpenAI transport failure from models.list."""
    return APIConnectionError(
        message="connection failed",
        request=httpx2.Request("GET", "https://api.openai.com/v1/models"),
    )


def mock_bedrock_control_plane(
    mocker: MockerFixture,
    foundations: Iterable[dict[str, Any]],
    *,
    profiles: Optional[Iterable[dict[str, Any]]] = None,
    side_effect: Optional[Exception] = None,
) -> Any:
    """Mock Bedrock ListFoundationModels / ListInferenceProfiles for discovery."""
    client = mocker.MagicMock()
    if side_effect is not None:
        client.list_foundation_models.side_effect = side_effect
    else:
        client.list_foundation_models.return_value = {
            "modelSummaries": list(foundations)
        }
    paginator = mocker.MagicMock()
    paginator.paginate.return_value = [
        {"inferenceProfileSummaries": list(profiles or [])}
    ]
    client.get_paginator.return_value = paginator
    return mocker.patch(
        "providers.inference.bedrock.provider.BedrockInferenceProvider"
        "._create_bedrock_client",
        return_value=client,
    )


def bedrock_inference_profile(
    profile_id: str,
    *foundation_model_ids: str,
    region: str = "us-east-1",
) -> dict[str, Any]:
    """Build a ListInferenceProfiles wire summary for discovery mocks."""
    return {
        "inferenceProfileId": profile_id,
        "models": [
            {"modelArn": (f"arn:aws:bedrock:{region}::foundation-model/{model_id}")}
            for model_id in foundation_model_ids
        ],
    }


def bedrock_access_denied_error() -> ClientError:
    """Return a realistic Bedrock ListFoundationModels access failure."""
    return ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "denied"}},
        "ListFoundationModels",
    )


def bedrock_foundation(
    model_id: str,
    *,
    modalities: Optional[list[str]] = None,
    inference_types: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Build a ListFoundationModels wire summary for discovery mocks."""
    summary: dict[str, Any] = {"modelId": model_id}
    if modalities is not None:
        summary["outputModalities"] = modalities
    if inference_types is not None:
        summary["inferenceTypesSupported"] = inference_types
    return summary


def mock_vertex_models_list(
    mocker: MockerFixture,
    *model_names: str,
) -> Any:
    """Mock Vertex ``aio.models.list``; return the awaitable mock for assertions."""

    class _AsyncIter:
        def __init__(self, items: list[Any]) -> None:
            self._items = items
            self._iter = iter(items)

        def __aiter__(self) -> "_AsyncIter":
            self._iter = iter(self._items)
            return self

        async def __anext__(self) -> Any:
            try:
                return next(self._iter)
            except StopIteration as exc:
                raise StopAsyncIteration from exc

    models = []
    for name in model_names:
        model = mocker.MagicMock()
        model.name = name
        model.supported_actions = ["generateContent"]
        models.append(model)

    list_mock = mocker.AsyncMock(return_value=_AsyncIter(models))
    pai_provider = mocker.MagicMock()
    pai_provider.client.aio.models.list = list_mock
    mocker.patch(
        "providers.inference.vertexai.provider.GoogleCloudProvider",
        return_value=pai_provider,
    )
    return list_mock


# vLLM OAuth2 fixtures: token and vLLM mock endpoints on separate hosts,
# so a routing handler can tell the two apart.
VLLM_OAUTH_TOKEN_URL = "https://idp.example.test/token"
VLLM_OAUTH_TOKEN_HOST = "idp.example.test"
VLLM_OAUTH_BASE_URL = "https://vllm.example.test/v1"
VLLM_OAUTH_TOKEN_PATH = httpx2.URL(VLLM_OAUTH_TOKEN_URL).path
VLLM_OAUTH_MODELS_PATH = f"{httpx2.URL(VLLM_OAUTH_BASE_URL).path}/models"
VLLM_OAUTH_CHAT_PATH = f"{httpx2.URL(VLLM_OAUTH_BASE_URL).path}/chat/completions"
VLLM_OAUTH_BASE_ORIGIN = httpx2.URL(VLLM_OAUTH_BASE_URL)

# The real client class captured at import time, before any patching, so
# the fake network patch cannot recurse into itself.
RealAsyncClient = httpx2.AsyncClient


def vllm_oauth_entry(
    *,
    skip_model_discovery: bool = True,
    client_secret: str = "test-client-secret",
) -> dict[str, Any]:
    """Build a vLLM provider entry whose config uses an OAuth2 block."""
    return {
        "type": "vllm",
        "id": "vllm",
        "skip_model_discovery": skip_model_discovery,
        "allowed_models": [CHAT],
        "config": {
            "base_url": VLLM_OAUTH_BASE_URL,
            "oauth": {
                "token_url": VLLM_OAUTH_TOKEN_URL,
                "client_id": "test-client-id",
                "client_secret": client_secret,
            },
        },
    }


def skip_openai_retry_sleep(mocker: MockerFixture) -> None:
    """Patch out the OpenAI SDK retry backoff sleep for this test.

    The SDK sleeps between retries of a request error, which slows tests
    that exercise the retry path without adding coverage.
    """

    async def skip_sleep(*args: Any, **kwargs: Any) -> None:
        del args, kwargs

    mocker.patch(
        "openai._base_client.AsyncAPIClient._sleep_for_retry",
        new=skip_sleep,
    )


class FakeVllmOAuthNetwork:  # pylint: disable=too-few-public-methods
    """Fake token and vLLM endpoints behind one recording handler.

    The token endpoint serves the scripted tokens in order and repeats
    the last one. The vLLM endpoint serves the model list and chat
    completions, streams when the chat request asks for it, and serves
    the scripted chat statuses in order. The chat bearers are recorded
    per request, because the OAuth2 auth flow mutates and reuses one
    request object across a 401 retry.

    Attributes:
        token_requests: Token endpoint requests received, in order.
        vllm_requests: vLLM endpoint requests received, in order.
        chat_bearers: Authorization header of each chat request, in order.

    """

    def __init__(
        self,
        *,
        tokens: Optional[list[str]] = None,
        token_status: int = 200,
        chat_statuses: Optional[list[int]] = None,
    ) -> None:
        """Script the tokens, the token status, and the chat statuses."""
        self.token_requests: list[httpx2.Request] = []
        self.vllm_requests: list[httpx2.Request] = []
        self.chat_bearers: list[str] = []
        self._tokens = tokens if tokens is not None else ["oauth-token-1"]
        self._token_status = token_status
        self._chat_statuses = chat_statuses if chat_statuses is not None else [200]

    async def handler(self, request: httpx2.Request) -> httpx2.Response:
        """Route one request to the token or the vLLM endpoint.

        Only the token POST, the models GET, and the chat POST are
        accepted, and the vLLM routes require the full configured origin.
        Anything else fails the test, so a wrong destination cannot pass.
        """
        if request.url.host == VLLM_OAUTH_TOKEN_HOST:
            if request.method != "POST" or request.url.path != VLLM_OAUTH_TOKEN_PATH:
                raise AssertionError(
                    f"unexpected token endpoint request: {request.method} {request.url}"
                )
            return self._token_reply(request)
        if (request.url.scheme, request.url.host, request.url.port) != (
            VLLM_OAUTH_BASE_ORIGIN.scheme,
            VLLM_OAUTH_BASE_ORIGIN.host,
            VLLM_OAUTH_BASE_ORIGIN.port,
        ):
            raise AssertionError(
                f"unexpected vLLM request: {request.method} {request.url}"
            )
        if request.method == "GET" and request.url.path == VLLM_OAUTH_MODELS_PATH:
            self.vllm_requests.append(request)
            return self._models_reply()
        if request.method == "POST" and request.url.path == VLLM_OAUTH_CHAT_PATH:
            self.vllm_requests.append(request)
            return self._chat_reply(request)
        raise AssertionError(f"unexpected vLLM request: {request.method} {request.url}")

    def _token_reply(self, request: httpx2.Request) -> httpx2.Response:
        self.token_requests.append(request)
        if self._token_status != 200:
            return httpx2.Response(self._token_status, json={"error": "invalid_client"})
        index = min(len(self.token_requests) - 1, len(self._tokens) - 1)
        return httpx2.Response(
            200,
            json={
                "access_token": self._tokens[index],
                "token_type": "Bearer",
                "expires_in": 3600,
            },
        )

    def _models_reply(self) -> httpx2.Response:
        """Build the model list."""
        return httpx2.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {
                        "id": CHAT["provider_model_id"],
                        "object": "model",
                        "owned_by": "vllm",
                    },
                    {
                        "id": EXTRA_DISCOVERED_ID,
                        "object": "model",
                        "owned_by": "vllm",
                    },
                ],
            },
        )

    def _chat_reply(self, request: httpx2.Request) -> httpx2.Response:
        """Build the chat completion reply, streaming when asked."""
        self.chat_bearers.append(request.headers["Authorization"])
        index = min(len(self.chat_bearers) - 1, len(self._chat_statuses) - 1)
        status = self._chat_statuses[index]
        if status != 200:
            return httpx2.Response(status, json={"error": "unauthorized"})
        body: dict[str, Any] = json.loads(request.content)
        if body.get("stream") is True:
            return self._streamed_chat_response()
        return self._chat_response()

    def token_form(self, index: int = 0) -> dict[str, str]:
        """Decode the form body of a recorded token request.

        Parameters:
            index: Which recorded token request to decode, in call order.

        """
        return dict(parse_qsl(self.token_requests[index].content.decode("utf-8")))

    def _chat_response(self) -> httpx2.Response:
        """Build a minimal chat completion response."""
        return httpx2.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "created": 1_736_200_800,
                "model": CHAT["provider_model_id"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "hello world"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    def _stream_chunk(
        self, delta: dict[str, Any], finish_reason: Optional[str]
    ) -> dict[str, Any]:
        """Build one chat completion chunk payload."""
        return {
            "id": "chatcmpl-test",
            "object": "chat.completion.chunk",
            "created": 1_736_200_800,
            "model": CHAT["provider_model_id"],
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
        }

    def _streamed_chat_response(self) -> httpx2.Response:
        """Build a minimal streamed chat completion response."""
        first = json.dumps(
            self._stream_chunk({"role": "assistant", "content": "hello world"}, None)
        )
        last = json.dumps(self._stream_chunk({}, "stop"))
        content = f"data: {first}\n\ndata: {last}\n\ndata: [DONE]\n\n"
        return httpx2.Response(
            200,
            content=content,
            headers={"content-type": "text/event-stream"},
        )


def fake_vllm_oauth_network(
    mocker: MockerFixture,
    *,
    tokens: Optional[list[str]] = None,
    token_status: int = 200,
    chat_statuses: Optional[list[int]] = None,
) -> FakeVllmOAuthNetwork:
    """Route every HTTP client created during the test through a fake network.

    The patch replaces httpx2.AsyncClient with a subclass that always uses
    the fake network's transport, so it covers both the vLLM client the
    provider creates and the token client the OAuth2 auth layer creates.
    It uses a subclass, not a function, because the OpenAI SDK checks the
    client with isinstance against httpx2.AsyncClient. mocker restores the
    real class after each test.
    """
    network = FakeVllmOAuthNetwork(
        tokens=tokens, token_status=token_status, chat_statuses=chat_statuses
    )
    transport = httpx2.MockTransport(network.handler)

    class TransportedAsyncClient(
        RealAsyncClient
    ):  # pylint: disable=too-few-public-methods
        """Async client that always routes through the fake network."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs["transport"] = transport
            super().__init__(*args, **kwargs)

    mocker.patch(
        "providers.inference.vllm.provider.httpx2.AsyncClient",
        new=TransportedAsyncClient,
    )
    return network
