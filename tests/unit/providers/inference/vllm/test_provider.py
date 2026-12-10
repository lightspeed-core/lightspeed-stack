"""Unit tests for the vLLM inference provider."""

# pylint: disable=redefined-outer-name,protected-access

from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from openai import APIConnectionError, AuthenticationError
from pydantic_ai import Agent
from pydantic_ai.embeddings.openai import OpenAIEmbeddingModel
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.vllm import VLLMProvider

from models.config import VllmInferenceProviderEntry
from providers.inference.catalog import CatalogModel
from providers.inference.errors import ModelDiscoveryError, ModelTypeNotSupportedError
from providers.inference.vllm.provider import VllmInferenceProvider

BASE_URL = "https://example.test/v1"
TOKEN_URL = "https://idp.example.test/token"
OAUTH_BLOCK: dict[str, Any] = {
    "token_url": TOKEN_URL,
    "client_id": "test-client-id",
    "client_secret": "test-client-secret",
}
# The real client class captured at import time, before any patching, so
# the transport patch cannot recurse into itself.
RealAsyncClient = httpx2.AsyncClient


def _entry(**config: Any) -> VllmInferenceProviderEntry:
    """Build a vLLM provider configuration."""
    return VllmInferenceProviderEntry.model_validate(
        {
            "type": "vllm",
            "id": "vllm",
            "config": {
                "base_url": BASE_URL,
                "api_key": "test-key",
                **config,
            },
        }
    )


def _oauth_entry() -> VllmInferenceProviderEntry:
    """Build a vLLM provider configuration with OAuth2 and no API key."""
    return _entry(api_key=None, oauth=OAUTH_BLOCK)


@pytest.fixture(name="no_sdk_backoff")
def no_sdk_backoff_fixture(mocker: Any) -> None:
    """Skip the OpenAI SDK retry backoff sleep for this test.

    The SDK sleeps between retries of a request error. The tests that
    exercise the retry path patch the sleep out, so the token endpoint
    replies fail fast.
    """

    async def skip_sleep(*args: Any, **kwargs: Any) -> None:
        del args, kwargs

    mocker.patch(
        "openai._base_client.AsyncAPIClient._sleep_for_retry",
        new=skip_sleep,
    )


@pytest.fixture
def provider() -> VllmInferenceProvider:
    """Create a vLLM provider."""
    return VllmInferenceProvider(_entry())


@pytest.fixture(name="fake_network")
def fake_network_fixture(
    mocker: Any,
) -> Callable[[httpx2.MockTransport], None]:
    """Route every HTTP client created during the test through a fake network.

    The returned function takes a MockTransport and replaces
    httpx2.AsyncClient with a subclass that always uses it. The patch
    changes the shared httpx2 module, so it covers both the vLLM client
    that provider.py creates and the token client that the auth layer
    creates. It uses a subclass, not a function, because library code
    checks the client with isinstance against httpx2.AsyncClient.
    mocker restores the real class after each test.
    """

    def inject(transport: httpx2.MockTransport) -> None:
        class TransportedAsyncClient(RealAsyncClient):
            """Async client that always routes through the given transport."""

            def __init__(self, *args: Any, **kwargs: Any) -> None:
                kwargs["transport"] = transport
                super().__init__(*args, **kwargs)

        mocker.patch(
            "providers.inference.vllm.provider.httpx2.AsyncClient",
            new=TransportedAsyncClient,
        )

    return inject


def _routing_transport(
    token_calls: list[httpx2.Request],
    vllm_calls: list[httpx2.Request],
    token_reply: Callable[[httpx2.Request], httpx2.Response],
) -> httpx2.MockTransport:
    """Build a transport that routes the token and vLLM hosts and records."""

    async def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "idp.example.test":
            token_calls.append(request)
            return token_reply(request)
        vllm_calls.append(request)
        return httpx2.Response(
            200,
            json={
                "object": "list",
                "data": [{"id": "test-model", "object": "model", "owned_by": "vllm"}],
            },
        )

    return httpx2.MockTransport(handler)


def _token_success_reply(request: httpx2.Request) -> httpx2.Response:
    """Return a successful token response."""
    del request
    return httpx2.Response(
        200,
        json={
            "access_token": "oauth-token-1",
            "token_type": "Bearer",
            "expires_in": 3600,
        },
    )


def test_build_provider_uses_config(provider: VllmInferenceProvider) -> None:
    """Builds a Pydantic AI provider with configured credentials and URL."""
    pai_provider = provider._build_provider()

    assert isinstance(pai_provider, VLLMProvider)
    assert str(pai_provider.client.base_url).rstrip("/") == BASE_URL
    assert pai_provider.client.api_key == "test-key"


def test_build_provider_allows_missing_api_key() -> None:
    """Builds a Pydantic AI provider when no API key is configured."""
    pai_provider = VllmInferenceProvider(_entry(api_key=None))._build_provider()

    assert isinstance(pai_provider, VLLMProvider)
    assert str(pai_provider.client.base_url).rstrip("/") == BASE_URL
    assert pai_provider.client.api_key == "api-key-not-set"


def test_build_provider_uses_vllm_base_url_env_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OAuth2 without a base_url falls back to the VLLM_BASE_URL variable."""
    monkeypatch.setenv("VLLM_BASE_URL", "https://env.example.test/v1")
    entry = VllmInferenceProviderEntry.model_validate(
        {"type": "vllm", "id": "vllm", "config": {"oauth": OAUTH_BLOCK}}
    )

    pai_provider = VllmInferenceProvider(entry)._build_provider()

    assert (
        str(pai_provider.client.base_url).rstrip("/") == "https://env.example.test/v1"
    )


@pytest.mark.asyncio
async def test_oauth_fetches_token_for_model_listing(
    fake_network: Callable[[httpx2.MockTransport], None],
) -> None:
    """Model listing through OAuth2 fetches a token and sends it to vLLM.

    The token request goes to the configured token URL. The bearer on the
    /models request is the token from the token endpoint, not the SDK
    placeholder.
    """
    token_calls: list[httpx2.Request] = []
    vllm_calls: list[httpx2.Request] = []
    # Both the token client and the vLLM client send their requests to
    # this fake network, which records them in the two lists.
    fake_network(_routing_transport(token_calls, vllm_calls, _token_success_reply))
    pai_provider = VllmInferenceProvider(_oauth_entry())._build_provider()

    models = await pai_provider.client.models.list()

    assert [model.id for model in models.data] == ["test-model"]
    assert len(token_calls) == 1
    assert str(token_calls[0].url) == TOKEN_URL
    assert len(vllm_calls) == 1
    assert vllm_calls[0].headers["Authorization"] == "Bearer oauth-token-1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model_id", "expected_type"),
    [
        ("gpt-5.6-luna", "llm"),
        ("text-embedding-3-small", "embedding"),
        ("meta-llama/Llama-3.2-1B-Instruct", "llm"),
        ("custom-model", "llm"),
    ],
)
async def test_discover_models_infers_model_types(
    provider: VllmInferenceProvider,
    mocker: Any,
    model_id: str,
    expected_type: str,
) -> None:
    """Discovers vLLM model IDs and applies the model-type inference fallback."""
    response = mocker.MagicMock()
    response.data = [mocker.MagicMock(id=model_id)]

    pai_provider = mocker.MagicMock(spec=VLLMProvider)
    pai_provider.client.models.list = mocker.AsyncMock(return_value=response)
    provider._provider = pai_provider

    discovered = await provider._discover_models()

    assert len(discovered) == 1
    assert discovered[0].provider_model_id == model_id
    assert discovered[0].model_type == expected_type
    pai_provider.client.models.list.assert_awaited_once_with()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cause",
    [
        APIConnectionError(
            message="connection failed",
            request=httpx2.Request("GET", f"{BASE_URL}/models"),
        ),
        AuthenticationError(
            message="unauthorized",
            response=httpx2.Response(
                401,
                request=httpx2.Request("GET", f"{BASE_URL}/models"),
            ),
            body=None,
        ),
    ],
    ids=["connection-error", "authentication-error"],
)
async def test_discover_models_wraps_api_error(
    provider: VllmInferenceProvider,
    mocker: Any,
    cause: Exception,
) -> None:
    """vLLM models.list API subclasses become ModelDiscoveryError."""
    pai_provider = mocker.MagicMock(spec=VLLMProvider)
    pai_provider.client.models.list = mocker.AsyncMock(side_effect=cause)
    provider._provider = pai_provider

    with pytest.raises(ModelDiscoveryError) as exc_info:
        await provider._discover_models()

    assert exc_info.value.provider_id == "vllm"
    assert str(exc_info.value) == "Failed to discover models for provider 'vllm'"
    assert exc_info.value.__cause__ is cause


@pytest.mark.usefixtures("no_sdk_backoff")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stream",
    [False, True],
    ids=["run", "run-stream"],
)
async def test_model_call_maps_token_endpoint_error_status(
    fake_network: Callable[[httpx2.MockTransport], None],
    stream: bool,
) -> None:
    """A token endpoint error status fails a model call as ModelAPIError.

    The auth layer turns the error status into a request error, so the
    SDK wraps it and Pydantic AI raises ModelAPIError instead of a raw
    httpx2 error. vLLM receives no request. Both the non-streaming and
    the streaming agent methods behave this way.
    """

    def token_reply(request: httpx2.Request) -> httpx2.Response:
        del request
        return httpx2.Response(503, json={"error": "token endpoint down"})

    token_calls: list[httpx2.Request] = []
    vllm_calls: list[httpx2.Request] = []
    fake_network(_routing_transport(token_calls, vllm_calls, token_reply))
    provider = VllmInferenceProvider(_oauth_entry())
    provider._provider = provider._build_provider()
    model = provider._create_llm(
        CatalogModel(
            name="chat",
            provider_model_id="test-model",
            model_type="llm",
        )
    )
    agent = Agent(model)

    with pytest.raises(ModelAPIError):
        if stream:
            async with agent.run_stream("hello"):
                pass
        else:
            await agent.run("hello")

    assert not vllm_calls


def test_create_llm_uses_openai_chat_model(
    provider: VllmInferenceProvider,
) -> None:
    """Creates a Pydantic AI chat model using the provider model ID."""
    pai_provider = provider._build_provider()
    provider._provider = pai_provider

    model = provider._create_llm(
        CatalogModel(
            name="chat",
            provider_model_id="meta-llama/Llama-3.2-1B-Instruct",
            model_type="llm",
        )
    )

    assert isinstance(model, OpenAIChatModel)
    assert model.model_name == "meta-llama/Llama-3.2-1B-Instruct"
    assert model.provider is pai_provider


def test_create_embedding_uses_openai_embedding_model(
    provider: VllmInferenceProvider,
) -> None:
    """Creates a Pydantic AI embedding model using the provider model ID."""
    pai_provider = provider._build_provider()
    provider._provider = pai_provider

    model = provider._create_embedding(
        CatalogModel(
            name="embed",
            provider_model_id="text-embedding-3-small",
            model_type="embedding",
        )
    )

    assert isinstance(model, OpenAIEmbeddingModel)
    assert model.model_name == "text-embedding-3-small"
    assert model._provider is pai_provider


def test_create_rerank_is_unsupported(
    provider: VllmInferenceProvider,
) -> None:
    """Rejects reranking because the vLLM provider does not support it."""
    with pytest.raises(ModelTypeNotSupportedError) as exc_info:
        provider._create_rerank(
            CatalogModel(
                name="rerank",
                provider_model_id="rerank-model",
                model_type="rerank",
            )
        )

    assert exc_info.value.model_type == "rerank"
    assert exc_info.value.provider_id == "vllm"


@pytest.mark.parametrize(
    ("model_id", "expected_type"),
    [
        ("text-embedding-3-small", "embedding"),
        ("gpt-5.6-luna", "llm"),
        ("meta-llama/Llama-3.2-1B-Instruct", "llm"),
        ("custom-model", "llm"),
    ],
)
def test_infer_model_type_uses_known_names_with_llm_fallback(
    provider: VllmInferenceProvider,
    model_id: str,
    expected_type: str,
) -> None:
    """Infers embedding from known names; unknown ids (including HF paths) are llm."""
    assert provider._infer_model_type(model_id) == expected_type
