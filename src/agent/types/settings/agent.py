"""Agent settings assembled from a query or Responses request."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from fastapi import Request

from agent.types.settings.client_function import ClientFunctionToolSettings
from agent.types.settings.compaction import CompactionSettings
from agent.types.settings.knowledge import KnowledgeSettings
from agent.types.settings.mcp import MCPSettings
from agent.types.settings.model import AgentModelSettings
from agent.types.settings.output import OutputSettings
from agent.types.settings.shield import ShieldSettings
from agent.types.settings.skill import SkillSettings
from agent.types.settings.step_persistence import StepPersistenceSettings
from models.api.requests import AGUIForwardedProps, QueryRequest
from models.api.requests.responses import ResponsesRequest
from providers.inference.registry import ProviderRegistry
from providers.inference.resolve import parse_responses_model_field
from utils.prompts import get_system_prompt


@dataclass
class AgentSettings:  # pylint: disable=too-many-instance-attributes
    """Settings for an agent."""

    provider: str
    model: str
    model_settings: AgentModelSettings = field(default_factory=AgentModelSettings)
    instructions: Optional[str] = None

    output: OutputSettings = field(default_factory=OutputSettings)
    compaction: CompactionSettings = field(default_factory=CompactionSettings)
    step_persistence: StepPersistenceSettings = field(
        default_factory=StepPersistenceSettings
    )

    skills: list[SkillSettings] = field(default_factory=list)
    shields: list[ShieldSettings] = field(default_factory=list)
    knowledge: KnowledgeSettings = field(default_factory=KnowledgeSettings)
    mcp_servers: list[MCPSettings] = field(default_factory=list)
    client_function_tools: list[ClientFunctionToolSettings] = field(
        default_factory=list
    )

    @property
    def model_id(self) -> str:
        """Return provider/catalog_model for quota, telemetry, and history."""
        return f"{self.provider}/{self.model}"

    @classmethod
    def from_query_request(
        cls, request: Request, query_request: QueryRequest, token: str
    ) -> AgentSettings:
        """Create agent settings from a query request and loaded configuration.

        Query values select the provider, model, and instructions. Omitted
        provider and model fall back to the configured inference defaults.
        Model settings stay empty because a query does not set generation or
        loop limits. Shields, knowledge sources, and MCP servers always include
        every configured entry. Omitted shield and knowledge-source ids leave them
        enabled; a provided list disables the rest. ``no_tools`` disables
        every MCP server. Skills, compaction, and step persistence come from
        configuration. The query does not select step persistence, so it stays
        enabled and the history service decides whether a store exists. A
        query answers in plain text, so the output settings stay at their
        default; the Responses request maps text.format (LCORE-4717).
        MCP headers are taken from the HTTP request and the auth token.

        Parameters:
            request: Incoming HTTP request. Used to build MCP headers.
            query_request: Incoming query whose agent-related fields are mapped.
            token: Authenticated user token. Used for Kubernetes MCP headers.

        Returns:
            Settings for the agent that should handle the query.

        """
        provider, model = ProviderRegistry().resolve_catalog_model_ids(
            "llm", query_request.provider, query_request.model
        )
        return cls(
            provider=provider,
            model=model,
            model_settings=AgentModelSettings.from_query_request(query_request),
            instructions=get_system_prompt(query_request.system_prompt),
            compaction=CompactionSettings.from_query_request(query_request),
            step_persistence=StepPersistenceSettings.from_query_request(query_request),
            skills=SkillSettings.from_query_request(query_request),
            shields=ShieldSettings.from_query_request(query_request),
            knowledge=KnowledgeSettings.from_query_request(query_request),
            mcp_servers=MCPSettings.from_query_request(request, query_request, token),
        )

    @classmethod
    def from_responses_request(
        cls,
        request: Request,
        responses_request: ResponsesRequest,
        token: str,
    ) -> AgentSettings:
        """Create agent settings from a Responses request and loaded configuration.

        ``model`` is ``provider/model``. A missing provider or model falls
        back to the configured inference default. ``instructions`` is the
        system prompt. Generation options and loop limits are copied onto
        model settings. Shields and knowledge sources include every
        configured entry. Omitted shield ids leave those shields enabled; a
        provided list disables the rest. Omitted tools leave every knowledge
        source enabled unless ``tool_choice`` is an allowed-tools filter
        without file search; file search tools select source ids.
        Client MCP tools become MCP settings. Client function tools become
        deferred tools the model can call and the client runs. Omitted
        tools add no MCP servers or client function tools.
        ``X-LCS-Merge-Server-Tools: true`` also enables every configured
        server. ``tool_choice`` does not change MCP selection.
        Skills come from configuration. Compaction resolves the same
        summarizer model as inference; its enabled flag comes from
        configuration. Step
        persistence follows ``store``. MCP headers for configured servers
        are taken from the HTTP request and the auth token.

        Parameters:
            request: Incoming HTTP request. Used to build MCP headers.
            responses_request: Incoming Responses request whose agent-related
                fields are mapped.
            token: Authenticated user token. Used for Kubernetes MCP headers.

        Returns:
            Settings for the agent that should handle the request.

        """
        provider_id, catalog_model = parse_responses_model_field(
            responses_request.model
        )
        provider, model = ProviderRegistry().resolve_catalog_model_ids(
            "llm", provider_id, catalog_model, responses_request.conversation
        )

        return cls(
            provider=provider,
            model=model,
            model_settings=AgentModelSettings.from_responses_request(responses_request),
            output=OutputSettings.from_responses_request(responses_request),
            instructions=get_system_prompt(
                responses_request.instructions, field_name="instructions"
            ),
            compaction=CompactionSettings.from_responses_request(responses_request),
            step_persistence=StepPersistenceSettings.from_responses_request(
                responses_request
            ),
            skills=SkillSettings.from_responses_request(responses_request),
            shields=ShieldSettings.from_responses_request(responses_request),
            knowledge=KnowledgeSettings.from_responses_request(responses_request),
            mcp_servers=MCPSettings.from_responses_request(
                request, responses_request, token
            ),
            client_function_tools=ClientFunctionToolSettings.from_responses_request(
                responses_request
            ),
        )

    @classmethod
    def from_agui_request(
        cls, request: Request, forwarded_props: AGUIForwardedProps, token: str
    ) -> AgentSettings:
        """Create agent settings from an AG-UI request and loaded configuration.

        The Lightspeed options of an AG-UI request travel in its
        ``forwardedProps``. They map the same way as a query request (see
        ``from_query_request``), except that step persistence is enabled only
        in server mode, where Lightspeed owns the chat history.

        Parameters:
            request: Incoming HTTP request. Used to build MCP headers.
            forwarded_props: Lightspeed options from the AG-UI request.
            token: Authenticated user token. Used for Kubernetes MCP headers.

        Returns:
            Settings for the agent that should handle the request.

        """
        provider, model = ProviderRegistry().resolve_catalog_model_ids(
            "llm", forwarded_props.provider, forwarded_props.model
        )
        return cls(
            provider=provider,
            model=model,
            instructions=get_system_prompt(forwarded_props.system_prompt),
            compaction=CompactionSettings.from_agui_request(forwarded_props),
            step_persistence=StepPersistenceSettings.from_agui_request(forwarded_props),
            skills=SkillSettings.from_agui_request(forwarded_props),
            shields=ShieldSettings.from_agui_request(forwarded_props),
            knowledge=KnowledgeSettings.from_agui_request(forwarded_props),
            mcp_servers=MCPSettings.from_agui_request(request, forwarded_props, token),
        )
