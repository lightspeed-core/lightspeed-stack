"""Integration tests for the vLLM OAuth2 provider through the registry."""

from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.exceptions import ModelAPIError
from pytest_mock import MockerFixture

from agent.factory import AgentFactory
from agent.types.settings import AgentSettings
from configuration import configuration
from models.common.agents import AgentRunDeps
from providers.inference.errors import ModelDiscoveryError
from providers.inference.registry import ProviderRegistry
from tests.integration.inference_registry._helpers import (
    CHAT,
    VLLM_OAUTH_TOKEN_URL,
    fake_vllm_oauth_network,
    load_inference,
    skip_openai_retry_sleep,
    vllm_oauth_entry,
)


def _catalog() -> list[dict[str, Any]]:
    """List the registry catalog without the metadata field."""
    return [
        model.model_dump(exclude={"metadata"})
        for model in ProviderRegistry().list_models()
    ]


@pytest.mark.asyncio
async def test_registry_vllm_oauth_startup_fetches_token_from_env(
    tmp_path: Path,
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OAuth2 startup fetches a token with the env-resolved secret, then discovers.

    The config is loaded from YAML with the client secret as an env
    reference, so this covers YAML loading, env resolution, and registry
    startup working together.
    """
    monkeypatch.setenv("VLLM_OAUTH_CLIENT_SECRET", "resolved-client-secret")
    network = fake_vllm_oauth_network(mocker)
    load_inference(
        tmp_path,
        [
            vllm_oauth_entry(
                skip_model_discovery=False,
                client_secret="${env.VLLM_OAUTH_CLIENT_SECRET}",
            )
        ],
    )

    await ProviderRegistry().initialize(configuration.inference)

    assert _catalog() == [CHAT]
    assert len(network.token_requests) == 1
    assert str(network.token_requests[0].url) == VLLM_OAUTH_TOKEN_URL
    assert network.token_form()["client_secret"] == "resolved-client-secret"
    models_requests = [
        request for request in network.vllm_requests if request.method == "GET"
    ]
    assert len(models_requests) == 1
    assert models_requests[0].headers["Authorization"] == "Bearer oauth-token-1"


@pytest.mark.asyncio
async def test_registry_vllm_oauth_token_error_status_aborts(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """A token endpoint error status aborts registry startup."""
    skip_openai_retry_sleep(mocker)
    network = fake_vllm_oauth_network(mocker, token_status=401)
    load_inference(tmp_path, [vllm_oauth_entry(skip_model_discovery=False)])

    with pytest.raises(ModelDiscoveryError) as exc_info:
        await ProviderRegistry().initialize(configuration.inference)

    assert exc_info.value.provider_id == "vllm"
    assert ProviderRegistry().list_providers() == []
    assert network.token_requests
    assert not network.vllm_requests


@pytest.mark.asyncio
async def test_registry_vllm_oauth_agents_share_one_token(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """Two agents built from one registry share a single cached token.

    skip_model_discovery keeps startup quiet, so the registry makes no
    token or vLLM request until the first agent runs.
    """
    network = fake_vllm_oauth_network(mocker)
    load_inference(tmp_path, [vllm_oauth_entry()])
    await ProviderRegistry().initialize(configuration.inference)

    assert _catalog() == [CHAT]
    assert not network.token_requests
    assert not network.vllm_requests

    settings = AgentSettings(provider="vllm", model="chat")
    first = await AgentFactory.create_agent(settings)
    second = await AgentFactory.create_agent(settings)

    first_result = await first.run("hello", deps=AgentRunDeps())
    second_result = await second.run("hello", deps=AgentRunDeps())

    assert first_result.output == "hello world"
    assert second_result.output == "hello world"
    assert len(network.chat_bearers) == 2
    assert set(network.chat_bearers) == {"Bearer oauth-token-1"}
    assert len(network.token_requests) == 1


@pytest.mark.asyncio
async def test_registry_vllm_oauth_model_call_maps_token_error_status(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """A token endpoint error status fails a model call as ModelAPIError.

    The auth layer turns the error status into a request error, so the
    SDK wraps it and Pydantic AI raises ModelAPIError instead of a raw
    httpx2 error. vLLM receives no request.
    """
    skip_openai_retry_sleep(mocker)
    network = fake_vllm_oauth_network(mocker, token_status=503)
    load_inference(tmp_path, [vllm_oauth_entry()])
    await ProviderRegistry().initialize(configuration.inference)

    agent = await AgentFactory.create_agent(
        AgentSettings(provider="vllm", model="chat")
    )

    with pytest.raises(ModelAPIError):
        await agent.run("hello", deps=AgentRunDeps())

    assert network.token_requests
    assert not network.vllm_requests


@pytest.mark.asyncio
async def test_registry_vllm_oauth_refreshes_and_retries_streamed_chat(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """A 401 on a streamed chat request triggers one refresh and a retry.

    The stream still delivers the reply, the two chat requests carry the
    rejected token and the new one, and the token endpoint is called
    twice.
    """
    network = fake_vllm_oauth_network(
        mocker,
        tokens=["oauth-token-1", "oauth-token-2"],
        chat_statuses=[401, 200],
    )
    load_inference(tmp_path, [vllm_oauth_entry()])
    await ProviderRegistry().initialize(configuration.inference)

    agent = await AgentFactory.create_agent(
        AgentSettings(provider="vllm", model="chat")
    )
    async with agent.run_stream("hello", deps=AgentRunDeps()) as result:
        chunks = [
            chunk async for chunk in result.stream_text(delta=True, debounce_by=None)
        ]
    text = "".join(chunks)

    assert text == "hello world"
    assert network.chat_bearers == [
        "Bearer oauth-token-1",
        "Bearer oauth-token-2",
    ]
    assert len(network.token_requests) == 2
