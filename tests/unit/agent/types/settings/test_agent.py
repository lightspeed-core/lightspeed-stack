"""Unit tests for agent settings assembled from a query or Responses request."""

from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import cast

from fastapi import Request
from pytest_mock import MockerFixture, MockType

from agent.types.settings.agent import AgentSettings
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
    InputToolMCP,
    ToolChoiceMode,
)

_SETTINGS_MODULES = (
    "agent.types.settings.agent",
    "agent.types.settings.compaction",
    "agent.types.settings.knowledge",
    "agent.types.settings.mcp",
    "agent.types.settings.shield",
    "agent.types.settings.skill",
)


def _store(rag_id: str) -> RagStore:
    """Build a FAISS store entry. The index file is not opened."""
    return RagStore(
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
        compaction=CompactionConfiguration(enabled=compaction_enabled),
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
            ModelContextProtocolServer(name="docs", url="https://mcp.example/docs"),
        ],
    )


def _install(
    mocker: MockerFixture,
    config: SimpleNamespace,
    prompt: str = "resolved prompt",
) -> MockType:
    """Patch settings configuration and system-prompt resolution."""
    for module in _SETTINGS_MODULES:
        mocker.patch(f"{module}.configuration", config)
    return mocker.patch(
        "agent.types.settings.agent.get_system_prompt",
        return_value=prompt,
    )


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
    prompt = _install(
        mocker,
        _configuration(skills=SkillsConfiguration(paths=[Path("skills/one")])),
    )
    query = QueryRequest(
        query="What is Kubernetes?",
        provider="watsonx",
        model="granite",
        system_prompt="Be brief",
        shield_ids=["pii"],
        vector_store_ids=[OKP_RAG_ID],
        no_tools=False,
    )

    settings = AgentSettings.from_query_request(_request(mocker), query, "token")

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


def test_omitted_query_fields_use_configuration_defaults(
    mocker: MockerFixture,
) -> None:
    """Omitted provider, model, and id lists keep the configured defaults enabled."""
    prompt = _install(mocker, _configuration(skills=None))
    query = QueryRequest(query="What is Kubernetes?", provider="", model="")

    settings = AgentSettings.from_query_request(_request(mocker), query, "token")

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
    query = QueryRequest(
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
    prompt = _install(
        mocker,
        _configuration(skills=SkillsConfiguration(paths=[Path("skills/one")])),
    )
    responses = _responses(
        model="watsonx/granite",
        instructions="Be brief",
        shield_ids=["pii"],
        tools=[
            InputToolFileSearch(vector_store_ids=[OKP_RAG_ID]),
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


def test_omitted_responses_fields_use_configuration_defaults(
    mocker: MockerFixture,
) -> None:
    """Omitted model, instructions, and tools keep the configured defaults."""
    prompt = _install(mocker, _configuration(skills=None))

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


def test_responses_model_without_provider_uses_the_default_provider(
    mocker: MockerFixture,
) -> None:
    """A model id without a provider prefix keeps the configured provider."""
    _install(mocker, _configuration(skills=None))

    settings = AgentSettings.from_responses_request(
        _request(mocker), _responses(model="granite"), "token"
    )

    assert settings.provider == "openai"
    assert settings.model == "granite"
    assert settings.compaction == CompactionSettings(
        provider="openai",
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
    )


class TestAgentSettingsFromAGUIRequest:
    """Agent settings assembled from AG-UI forwarded props."""

    def test_forwarded_props_select_the_agent(self, mocker: MockerFixture) -> None:
        """Forwarded props select the model, shields, knowledge, and persistence."""
        prompt = _install(
            mocker,
            _configuration(skills=SkillsConfiguration(paths=[Path("skills/one")])),
        )
        props = AGUIForwardedProps(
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

    def test_omitted_forwarded_props_leave_model_unresolved(
        self, mocker: MockerFixture
    ) -> None:
        """Empty forwarded props leave provider and model for the registry.

        Unlike a query request, the AG-UI path does not fill in inference
        defaults. The default client mode disables step persistence.
        """
        prompt = _install(mocker, _configuration(skills=None))

        settings = AgentSettings.from_agui_request(
            _request(mocker), AGUIForwardedProps(), "token"
        )

        prompt.assert_called_once_with(None)
        assert settings.provider is None
        assert settings.model is None
        assert settings.compaction == CompactionSettings(
            provider=None, model=None, enabled=True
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

    def test_blank_provider_and_model_become_none(self, mocker: MockerFixture) -> None:
        """Blank provider and model strings are normalized to ``None``."""
        _install(mocker, _configuration(skills=None))

        settings = AgentSettings.from_agui_request(
            _request(mocker), AGUIForwardedProps(provider="", model=""), "token"
        )

        assert settings.provider is None
        assert settings.model is None

    def test_empty_selections_disable_optional_capabilities(
        self, mocker: MockerFixture
    ) -> None:
        """Empty id lists, disabled tools, and disabled compaction turn those off."""
        _install(mocker, _configuration(skills=None, compaction_enabled=False))
        props = AGUIForwardedProps(
            shield_ids=[],
            vector_store_ids=[],
            no_tools=True,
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
