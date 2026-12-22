"""Unit tests for compaction settings built from a query or Responses request."""

from types import SimpleNamespace

from pytest_mock import MockerFixture, MockType

from agent.types.settings.compaction import CompactionSettings
from models.api.requests import AGUIForwardedProps, QueryRequest
from models.api.requests.responses import ResponsesRequest
from models.config import CompactionConfiguration, InferenceConfiguration

_CONVERSATION_ID = "123e4567-e89b-12d3-a456-426614174000"


def _query(
    *,
    provider: str | None = None,
    model: str | None = None,
) -> QueryRequest:
    """Build a query with optional provider and model overrides."""
    return QueryRequest.model_construct(
        query="What is Kubernetes?",
        provider=provider,
        model=model,
    )


def _responses(
    model: str | None = None,
    *,
    conversation: str | None = None,
) -> ResponsesRequest:
    """Build a Responses request with an optional provider/model id."""
    return ResponsesRequest(
        input="What is Kubernetes?",
        model=model,
        conversation=conversation,
    )


def _install(mocker: MockerFixture, *, enabled: bool) -> MockType:
    """Point compaction settings at config and return the registry mock."""
    mocker.patch(
        "agent.types.settings.compaction.configuration",
        SimpleNamespace(
            inference=InferenceConfiguration(
                default_provider="openai",
                default_model="default-model",
            ),
            compaction=CompactionConfiguration.model_construct(enabled=enabled),
        ),
    )
    registry = mocker.Mock()

    def resolve_catalog_model_ids(
        _model_type: str,
        provider_id: str | None = None,
        model_id: str | None = None,
        conversation_id: str | None = None,
    ) -> tuple[str, str]:
        if provider_id is not None and model_id is not None:
            return provider_id, model_id
        if conversation_id == _CONVERSATION_ID:
            return "openai", "conv-chat"
        return "openai", "default-model"

    registry.resolve_catalog_model_ids.side_effect = resolve_catalog_model_ids
    mocker.patch(
        "agent.types.settings.compaction.ProviderRegistry", return_value=registry
    )
    return registry


def test_request_provider_and_model_are_used(mocker: MockerFixture) -> None:
    """An explicit query provider and model select the summarizer."""
    registry = _install(mocker, enabled=True)

    settings = CompactionSettings.from_query_request(
        _query(provider="watsonx", model="granite")
    )

    registry.resolve_catalog_model_ids.assert_called_once_with(
        "llm", "watsonx", "granite"
    )
    assert settings == CompactionSettings(
        provider="watsonx",
        model="granite",
        enabled=True,
    )


def test_omitted_provider_and_model_use_inference_defaults(
    mocker: MockerFixture,
) -> None:
    """Omitted query values defer llm resolution to the registry."""
    registry = _install(mocker, enabled=False)

    settings = CompactionSettings.from_query_request(_query())

    registry.resolve_catalog_model_ids.assert_called_once_with("llm", None, None)
    assert settings.provider == "openai"
    assert settings.model == "default-model"
    assert settings.enabled is False


def test_responses_model_id_selects_provider_and_model(mocker: MockerFixture) -> None:
    """A provider/model id selects the summarizer."""
    registry = _install(mocker, enabled=True)

    settings = CompactionSettings.from_responses_request(_responses("watsonx/granite"))

    registry.resolve_catalog_model_ids.assert_called_once_with(
        "llm", "watsonx", "granite", None
    )
    assert settings == CompactionSettings(
        provider="watsonx",
        model="granite",
        enabled=True,
    )


def test_omitted_responses_model_uses_inference_defaults(
    mocker: MockerFixture,
) -> None:
    """An omitted Responses model falls back through registry resolution."""
    registry = _install(mocker, enabled=False)

    settings = CompactionSettings.from_responses_request(_responses())

    registry.resolve_catalog_model_ids.assert_called_once_with("llm", None, None, None)
    assert settings.provider == "openai"
    assert settings.model == "default-model"
    assert settings.enabled is False


def test_omitted_responses_model_uses_conversation_last_used(
    mocker: MockerFixture,
) -> None:
    """An omitted model with a conversation uses last-used llm from the registry."""
    registry = _install(mocker, enabled=True)

    settings = CompactionSettings.from_responses_request(
        _responses(conversation=_CONVERSATION_ID)
    )

    registry.resolve_catalog_model_ids.assert_called_once_with(
        "llm", None, None, _CONVERSATION_ID
    )
    assert settings == CompactionSettings(
        provider="openai",
        model="conv-chat",
        enabled=True,
    )


def test_agui_provider_and_model_are_used(mocker: MockerFixture) -> None:
    """An explicit AG-UI provider and model select the summarizer."""
    registry = _install(mocker, enabled=True)

    settings = CompactionSettings.from_agui_request(
        AGUIForwardedProps.model_construct(
            provider="watsonx", model="granite", mode="server"
        )
    )

    registry.resolve_catalog_model_ids.assert_called_once_with(
        "llm", "watsonx", "granite"
    )

    assert settings == CompactionSettings(
        provider="watsonx",
        model="granite",
        enabled=True,
    )


def test_agui_omitted_provider_and_model_resolve_to_default(
    mocker: MockerFixture,
) -> None:
    """Omitted or blank AG-UI values become None; the registry resolves them later."""
    registry = _install(mocker, enabled=False)

    settings = CompactionSettings.from_agui_request(
        AGUIForwardedProps.model_construct(provider=None, model=None)
    )

    registry.resolve_catalog_model_ids.assert_called_once_with("llm", None, None)

    assert settings == CompactionSettings(
        provider="openai", model="default-model", enabled=False
    )


def test_agui_server_mode_respects_disabled_configuration(
    mocker: MockerFixture,
) -> None:
    """Server mode still honors compaction being disabled in configuration."""
    _install(mocker, enabled=False)

    settings = CompactionSettings.from_agui_request(
        AGUIForwardedProps.model_construct(mode="server")
    )

    assert settings.enabled is False


def test_agui_client_mode_disables_compaction(mocker: MockerFixture) -> None:
    """Client mode disables compaction even when configuration enables it."""
    registry = _install(mocker, enabled=True)

    settings = CompactionSettings.from_agui_request(
        AGUIForwardedProps.model_construct(
            provider="watsonx", model="granite", mode="client"
        )
    )

    registry.resolve_catalog_model_ids.assert_called_once_with(
        "llm", "watsonx", "granite"
    )
    assert settings == CompactionSettings(
        provider="watsonx",
        model="granite",
        enabled=False,
    )


def test_agui_default_mode_disables_compaction(mocker: MockerFixture) -> None:
    """The default AG-UI mode is client, so compaction is disabled."""
    _install(mocker, enabled=True)

    settings = CompactionSettings.from_agui_request(
        AGUIForwardedProps.model_construct()
    )

    assert settings.enabled is False
