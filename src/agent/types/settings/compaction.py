"""Compaction settings for an agent."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from configuration import configuration
from models.api.requests import AGUIForwardedProps, QueryRequest
from models.api.requests.responses import ResponsesRequest
from providers.inference.registry import ProviderRegistry
from providers.inference.resolve import parse_responses_model_field


@dataclass
class CompactionSettings:
    """Settings for compaction."""

    provider: Optional[str] = None
    model: Optional[str] = None
    enabled: bool = True

    @classmethod
    def from_query_request(cls, request: QueryRequest) -> CompactionSettings:
        """Build compaction settings from a query and loaded configuration.

        Provider and model use the same registry resolution as inference.
        ``enabled`` comes from compaction configuration.

        Parameters:
            request: Incoming query.

        Returns:
            Compaction settings for the query.

        """
        provider, model = ProviderRegistry().resolve_catalog_model_ids(
            "llm", request.provider, request.model
        )
        return cls(
            enabled=configuration.compaction.enabled,
            provider=provider,
            model=model,
        )

    @classmethod
    def from_responses_request(cls, request: ResponsesRequest) -> CompactionSettings:
        """Build compaction settings from a Responses request and configuration.

        ``model`` is ``provider/model``. Resolution matches inference: explicit
        ids, then conversation last-used, then configured defaults.
        ``enabled`` comes from compaction configuration.

        Parameters:
            request: Incoming Responses request.

        Returns:
            Compaction settings for the request.

        """
        provider_id, catalog_model = parse_responses_model_field(request.model)
        provider, model = ProviderRegistry().resolve_catalog_model_ids(
            "llm", provider_id, catalog_model, request.conversation
        )
        return cls(
            enabled=configuration.compaction.enabled,
            provider=provider,
            model=model,
        )

    @classmethod
    def from_agui_request(cls, request: AGUIForwardedProps) -> CompactionSettings:
        """Build compaction settings for an AG-UI request.

        Provider and model use the same registry resolution as inference.
        Compaction only applies in ``server`` mode, where the server persists
        the conversation history. In ``server`` mode, ``enabled`` comes from
        compaction configuration; in ``client`` mode the client owns the
        history, so compaction is always disabled.

        Parameters:
            request: Lightspeed options from the AG-UI request's
                ``forwardedProps``. Supplies the provider, model, and mode.

        Returns:
            Compaction settings for the AGUI request.

        """
        provider, model = ProviderRegistry().resolve_catalog_model_ids(
            "llm", request.provider, request.model
        )
        return cls(
            enabled=(
                configuration.compaction.enabled if request.mode == "server" else False
            ),
            provider=provider,
            model=model,
        )
