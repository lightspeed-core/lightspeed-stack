"""Unit tests for agent settings assembled from a query or Responses request."""

from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import cast

from fastapi import Request
from pytest_mock import MockerFixture, MockType

from agent.types.settings.agent import AgentSettings
from agent.types.settings.client_function import ClientFunctionToolSettings
from agent.types.settings.compaction import CompactionSettings
from agent.types.settings.knowledge import (
    KnowledgeSourceSettings,
    OKPKnowledgeSourceSettings,
)
from agent.types.settings.mcp import MCPSettings
from agent.types.settings.model import AgentModelSettings
from agent.types.settings.shield import ShieldSettings
from agent.types.settings.skill import SkillSettings
from agent.types.settings.step_persistence import StepPersistenceSettings
from configuration import configuration
from constants import OKP_RAG_ID
from knowledge.sources.okp import OkpProductFilter
from models.api.requests import AGUIForwardedProps, QueryRequest
from models.api.requests.responses import ResponsesRequest
from models.config import (
    ByokConfiguration,
    CompactionConfiguration,
    InferenceConfiguration,
    ModelContextProtocolServer,
    RagConfiguration,
    RagStore,
    RetrievalConfiguration,
    RetrievalStrategyConfiguration,
    SkillsConfiguration,
)
from responses.models import (
    InputTool,
    InputToolFileSearch,
    InputToolFunction,
    InputToolMCP,
    ToolChoiceMode,
)

_SETTINGS_MODULES = (
    "agent.types.settings.compaction",
    "agent.types.settings.knowledge",
    "agent.types.settings.mcp",
    "agent.types.settings.shield",
    "agent.types.settings.skill",
)


def _store(rag_id: str) -> RagStore:
    """Build a FAISS store entry. The index file is not opened."""
    return RagStore.model_construct(
        rag_id=rag_id,
        backend="faiss",
        vector_db_id=f"vs_{rag_id}",
        db_path=f"/tmp/{rag_id}.db",
    )


def _configuration(
    *,
    skills: SkillsConfiguration | None,
    compaction_enabled: bool = True,
) -> SimpleNamespace:
    """Build the configuration object every settings module reads."""
    return SimpleNamespace(
        inference=InferenceConfiguration(
            default_provider="openai",
            default_model="default-model",
        ),
        compaction=CompactionConfiguration.model_construct(enabled=compaction_enabled),
        skills=skills,
        shields=[SimpleNamespace(name="topic"), SimpleNamespace(name="pii")],
        rag=RagConfiguration(
            byok=ByokConfiguration(stores=[_store("alpha")]),
            retrieval=RetrievalConfiguration(
                inline=RetrievalStrategyConfiguration(sources=["alpha", OKP_RAG_ID]),
                tool=RetrievalStrategyConfiguration(sources=["alpha"]),
            ),
        ),
        mcp_servers=[
            ModelContextProtocolServer.model_construct(
                name="docs", url="https://mcp.example/docs"
            ),
        ],
    )


def _install(
    mocker: MockerFixture,
    config: SimpleNamespace,
    prompt: str = "resolved prompt",
) -> tuple[MockType, MockType]:
    """Patch settings configuration, registry, and system-prompt resolution."""
    for module in _SETTINGS_MODULES:
        mocker.patch(f"{module}.configuration", config)
    registry = mocker.Mock()

    def resolve_catalog_model_ids(
        _model_type: str,
        provider_id: str | None = None,
        model_id: str | None = None,
        _conversation_id: str | None = None,
    ) -> tuple[str, str]:
        if provider_id is not None and model_id is not None:
            return provider_id, model_id
        return (
            config.inference.default_provider,
            config.inference.default_model,
        )

    registry.resolve_catalog_model_ids.side_effect = resolve_catalog_model_ids
    mocker.patch("agent.types.settings.agent.ProviderRegistry", return_value=registry)
    mocker.patch(
        "agent.types.settings.compaction.ProviderRegistry", return_value=registry
    )
    prompt_mock = mocker.patch(
        "agent.types.settings.agent.get_system_prompt",
        return_value=prompt,
    )
    return prompt_mock, registry


def _responses(
    *,
    model: str | None = None,
    instructions: str | None = None,
    shield_ids: list[str] | None = None,
    tools: Sequence[InputTool] | None = None,
    tool_choice: ToolChoiceMode | None = None,
    store: bool = True,
) -> ResponsesRequest:
    """Build a Responses request. Omitted tools stay omitted."""
    return ResponsesRequest(
        input="What is Kubernetes?",
        model=model,
        instructions=instructions,
        shield_ids=shield_ids,
        tools=None if tools is None else list(tools),
        tool_choice=tool_choice,
        store=store,
    )


def _request(mocker: MockerFixture) -> Request:
    """Build a request with no client MCP headers."""
    request = mocker.Mock(spec=Request)
    request.headers = {"MCP-HEADERS": "{}"}
    return cast(Request, request)


def test_query_fields_select_the_agent(mocker: MockerFixture) -> None:
    """Query values override defaults and select shields and knowledge sources."""
    prompt, registry = _install(
        mocker,
        _configuration(skills=SkillsConfiguration(paths=[Path("skills/one")])),
    )
    query = QueryRequest.model_construct(
        query="What is Kubernetes?",
        provider="watsonx",
        model="granite",
        system_prompt="Be brief",
        shield_ids=["pii"],
        vector_store_ids=[OKP_RAG_ID],
        no_tools=False,
    )

    settings = AgentSettings.from_query_request(_request(mocker), query, "token")

    assert registry.resolve_catalog_model_ids.call_count == 2
    registry.resolve_catalog_model_ids.assert_called_with("llm", "watsonx", "granite")
    prompt.assert_called_once_with("Be brief")
    assert settings.provider == "watsonx"
    assert settings.model == "granite"
    assert settings.instructions == "resolved prompt"
    assert settings.model_settings == AgentModelSettings()
    assert settings.compaction == CompactionSettings(
        provider="watsonx",
        model="granite",
        enabled=True,
    )
    assert settings.step_persistence == StepPersistenceSettings(enabled=True)
    assert settings.skills == [SkillSettings(path="skills/one")]
    assert settings.shields == [
        ShieldSettings(id="topic", enabled=False),
        ShieldSettings(id="pii", enabled=True),
    ]
    assert settings.knowledge.sources == [
        KnowledgeSourceSettings(id="alpha", enabled=False),
        OKPKnowledgeSourceSettings(id=OKP_RAG_ID, enabled=True),
    ]
    assert settings.mcp_servers == [
        MCPSettings(id="docs", url="https://mcp.example/docs", headers={}, enabled=True)
    ]
    assert settings.client_function_tools == []


def test_omitted_query_fields_use_configuration_defaults(
    mocker: MockerFixture,
) -> None:
    """Omitted provider and model defer llm resolution to the registry."""
    prompt, registry = _install(mocker, _configuration(skills=None))
    query = QueryRequest.model_construct(query="What is Kubernetes?")

    settings = AgentSettings.from_query_request(_request(mocker), query, "token")

    assert registry.resolve_catalog_model_ids.call_count == 2
    registry.resolve_catalog_model_ids.assert_called_with("llm", None, None)
    prompt.assert_called_once_with(None)
    assert settings.provider == "openai"
    assert settings.model == "default-model"
    assert settings.compaction == CompactionSettings(
        provider="openai",
        model="default-model",
        enabled=True,
    )
    assert settings.step_persistence == StepPersistenceSettings(enabled=True)
    assert settings.skills == []
    assert [shield.enabled for shield in settings.shields] == [True, True]
    assert [source.enabled for source in settings.knowledge.sources] == [True, True]


def test_empty_selections_disable_optional_capabilities(
    mocker: MockerFixture,
) -> None:
    """Empty id lists, disabled tools, and disabled compaction turn those features off."""
    _install(mocker, _configuration(skills=None, compaction_enabled=False))
    query = QueryRequest.model_construct(
        query="What is Kubernetes?",
        shield_ids=[],
        vector_store_ids=[],
        no_tools=True,
    )

    settings = AgentSettings.from_query_request(_request(mocker), query, "token")

    assert settings.compaction.enabled is False
    assert not settings.skills
    assert [shield.enabled for shield in settings.shields] == [False, False]
    assert [source.enabled for source in settings.knowledge.sources] == [False, False]
    assert settings.mcp_servers == [
        MCPSettings(
            id="docs", url="https://mcp.example/docs", headers={}, enabled=False
        )
    ]


def test_responses_fields_select_the_agent(mocker: MockerFixture) -> None:
    """Responses values select the model, shields, sources, and MCP servers."""
    prompt, _registry = _install(
        mocker,
        _configuration(skills=SkillsConfiguration(paths=[Path("skills/one")])),
    )
    responses = _responses(
        model="watsonx/granite",
        instructions="Be brief",
        shield_ids=["pii"],
        tools=[
            InputToolFileSearch(vector_store_ids=[OKP_RAG_ID]),
            InputToolFunction(
                name="lookup",
                description="Look something up",
                parameters=None,
            ),
            InputToolMCP(server_label="docs", server_url="https://mcp.example/docs"),
        ],
    )

    settings = AgentSettings.from_responses_request(
        _request(mocker), responses, "token"
    )

    prompt.assert_called_once_with("Be brief", field_name="instructions")
    assert settings.provider == "watsonx"
    assert settings.model == "granite"
    assert settings.instructions == "resolved prompt"
    assert settings.model_settings == AgentModelSettings(
        max_tool_calls=configuration.inference.max_tool_calls,
        max_infer_iters=configuration.inference.max_infer_iters,
    )
    assert settings.compaction == CompactionSettings(
        provider="watsonx",
        model="granite",
        enabled=True,
    )
    assert settings.step_persistence == StepPersistenceSettings(enabled=True)
    assert settings.skills == [SkillSettings(path="skills/one")]
    assert settings.shields == [
        ShieldSettings(id="topic", enabled=False),
        ShieldSettings(id="pii", enabled=True),
    ]
    assert settings.knowledge.sources == [
        KnowledgeSourceSettings(id="alpha", enabled=False),
        OKPKnowledgeSourceSettings(id=OKP_RAG_ID, enabled=True),
    ]
    assert settings.mcp_servers == [
        MCPSettings(id="docs", url="https://mcp.example/docs", headers={}, enabled=True)
    ]
    assert settings.client_function_tools == [
        ClientFunctionToolSettings(name="lookup", description="Look something up")
    ]


def test_omitted_responses_fields_use_configuration_defaults(
    mocker: MockerFixture,
) -> None:
    """Omitted model, instructions, and tools keep the configured defaults."""
    prompt, _registry = _install(mocker, _configuration(skills=None))

    settings = AgentSettings.from_responses_request(
        _request(mocker), _responses(), "token"
    )

    prompt.assert_called_once_with(None, field_name="instructions")
    assert settings.provider == "openai"
    assert settings.model == "default-model"
    assert settings.compaction == CompactionSettings(
        provider="openai",
        model="default-model",
        enabled=True,
    )
    assert settings.step_persistence == StepPersistenceSettings(enabled=True)
    assert not settings.skills
    assert [shield.enabled for shield in settings.shields] == [True, True]
    assert [source.enabled for source in settings.knowledge.sources] == [True, True]
    assert settings.mcp_servers == []
    assert settings.client_function_tools == []


def test_responses_explicit_model_resolves_llm(
    mocker: MockerFixture,
) -> None:
    """An explicit ``provider/model`` id is used for registry resolution."""
    _install(mocker, _configuration(skills=None))

    settings = AgentSettings.from_responses_request(
        _request(mocker), _responses(model="watsonx/granite"), "token"
    )

    assert settings.provider == "watsonx"
    assert settings.model == "granite"
    assert settings.compaction == CompactionSettings(
        provider="watsonx",
        model="granite",
        enabled=True,
    )


def test_responses_empty_selections_disable_optional_capabilities(
    mocker: MockerFixture,
) -> None:
    """Empty selections turn optional capabilities off.

    An empty tools list disables every knowledge source and adds no MCP
    servers. ``tool_choice`` of ``none`` does not change source selection.
    ``store`` false disables step persistence.
    """
    _install(mocker, _configuration(skills=None, compaction_enabled=False))
    responses = _responses(
        shield_ids=[],
        tools=[],
        tool_choice=ToolChoiceMode.NONE,
        store=False,
    )

    settings = AgentSettings.from_responses_request(
        _request(mocker), responses, "token"
    )

    assert settings.compaction.enabled is False
    assert settings.step_persistence == StepPersistenceSettings(enabled=False)
    assert not settings.skills
    assert [shield.enabled for shield in settings.shields] == [False, False]
    assert [source.enabled for source in settings.knowledge.sources] == [False, False]
    assert settings.mcp_servers == []
    assert settings.client_function_tools == []


def test_responses_generation_fields_become_model_settings(
    mocker: MockerFixture,
) -> None:
    """Responses generation and loop limits are copied onto model settings."""
    _install(mocker, _configuration(skills=None))
    responses = ResponsesRequest(
        input="What is Kubernetes?",
        max_output_tokens=64,
        temperature=0.5,
        max_tool_calls=3,
    )

    settings = AgentSettings.from_responses_request(
        _request(mocker), responses, "token"
    )

    assert settings.model_settings == AgentModelSettings(
        max_output_tokens=64,
        temperature=0.5,
        max_tool_calls=3,
        max_infer_iters=configuration.inference.max_infer_iters,
    )


class TestAgentSettingsFromAGUIRequest:
    """Agent settings assembled from AG-UI forwarded props."""

    def test_forwarded_props_select_the_agent(self, mocker: MockerFixture) -> None:
        """Forwarded props select the model, shields, knowledge, and persistence."""
        prompt, registry = _install(
            mocker,
            _configuration(skills=SkillsConfiguration(paths=[Path("skills/one")])),
        )
        props = AGUIForwardedProps.model_construct(
            provider="watsonx",
            model="granite",
            mode="server",
            system_prompt="Be brief",
            shield_ids=["pii"],
            vector_store_ids=[OKP_RAG_ID],
            no_tools=False,
            okp_products=[OkpProductFilter("rhel")],
        )

        settings = AgentSettings.from_agui_request(_request(mocker), props, "token")

        prompt.assert_called_once_with("Be brief")
        assert registry.resolve_catalog_model_ids.call_count == 2
        registry.resolve_catalog_model_ids.assert_called_with(
            "llm", "watsonx", "granite"
        )
        assert settings.provider == "watsonx"
        assert settings.model == "granite"
        assert settings.instructions == "resolved prompt"
        assert settings.compaction == CompactionSettings(
            provider="watsonx",
            model="granite",
            enabled=True,
        )
        assert settings.step_persistence == StepPersistenceSettings(enabled=True)
        assert settings.skills == [SkillSettings(path="skills/one")]
        assert settings.shields == [
            ShieldSettings(id="topic", enabled=False),
            ShieldSettings(id="pii", enabled=True),
        ]
        assert settings.knowledge.sources == [
            KnowledgeSourceSettings(id="alpha", enabled=False),
            OKPKnowledgeSourceSettings(
                id=OKP_RAG_ID, enabled=True, products=[OkpProductFilter("rhel")]
            ),
        ]
        assert settings.mcp_servers == [
            MCPSettings(
                id="docs", url="https://mcp.example/docs", headers={}, enabled=True
            )
        ]

    def test_omitted_forwarded_props_resolve_to_default_model(
        self, mocker: MockerFixture
    ) -> None:
        """Empty forwarded props leave provider and model for the registry.

        Unlike a query request, the AG-UI path does not fill in inference
        defaults. The default client mode disables step persistence and
        compaction.
        """
        prompt, registry = _install(mocker, _configuration(skills=None))
        props = AGUIForwardedProps.model_construct()

        settings = AgentSettings.from_agui_request(_request(mocker), props, "token")

        prompt.assert_called_once_with(None)
        assert registry.resolve_catalog_model_ids.call_count == 2
        registry.resolve_catalog_model_ids.assert_called_with("llm", None, None)
        assert settings.provider == "openai"
        assert settings.model == "default-model"
        assert settings.compaction == CompactionSettings(
            provider="openai", model="default-model", enabled=False
        )
        assert settings.step_persistence == StepPersistenceSettings(enabled=False)
        assert settings.skills == []
        assert [shield.enabled for shield in settings.shields] == [True, True]
        assert [source.enabled for source in settings.knowledge.sources] == [
            True,
            True,
        ]
        assert settings.mcp_servers == [
            MCPSettings(
                id="docs", url="https://mcp.example/docs", headers={}, enabled=True
            )
        ]

    def test_empty_selections_disable_optional_capabilities(
        self, mocker: MockerFixture
    ) -> None:
        """Empty id lists, disabled tools, and disabled compaction turn those off."""
        _install(mocker, _configuration(skills=None, compaction_enabled=False))
        props = AGUIForwardedProps.model_construct(
            mode="server", shield_ids=[], vector_store_ids=[], no_tools=True
        )

        settings = AgentSettings.from_agui_request(_request(mocker), props, "token")

        assert settings.compaction.enabled is False
        assert settings.skills == []
        assert [shield.enabled for shield in settings.shields] == [False, False]
        assert [source.enabled for source in settings.knowledge.sources] == [
            False,
            False,
        ]
        assert settings.mcp_servers == [
            MCPSettings(
                id="docs", url="https://mcp.example/docs", headers={}, enabled=False
            )
        ]
