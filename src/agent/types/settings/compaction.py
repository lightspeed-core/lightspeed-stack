"""Compaction settings for an agent."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from configuration import configuration
from models.api.requests import AGUIForwardedProps, QueryRequest
from models.api.requests.responses import ResponsesRequest
from utils.query import extract_provider_and_model_from_model_id


@dataclass
class CompactionSettings:
    """Settings for compaction."""

    provider: Optional[str] = None
    model: Optional[str] = None
    enabled: bool = True

    @classmethod
    def from_query_request(cls, request: QueryRequest) -> CompactionSettings:
        """Build compaction settings from a query and loaded configuration.

        The query selects the provider and model. Omitted values fall back to
        the configured inference defaults. ``enabled`` comes from compaction
        configuration.

        Parameters:
            request: Incoming query.

        Returns:
            Compaction settings for the query.

        """
        return cls(
            enabled=configuration.compaction.enabled,
            provider=request.provider or configuration.inference.default_provider,
            model=request.model or configuration.inference.default_model,
        )

    @classmethod
    def from_responses_request(cls, request: ResponsesRequest) -> CompactionSettings:
        """Build compaction settings from a Responses request and configuration.

        ``model`` is ``provider/model``. A missing provider or model falls
        back to the configured inference default. ``enabled`` comes from
        compaction configuration.

        Parameters:
            request: Incoming Responses request.

        Returns:
            Compaction settings for the request.

        """
        provider, model = extract_provider_and_model_from_model_id(request.model or "")
        return cls(
            enabled=configuration.compaction.enabled,
            provider=provider or configuration.inference.default_provider,
            model=model or configuration.inference.default_model,
        )

    @classmethod
    def from_agui_request(cls, request: AGUIForwardedProps) -> CompactionSettings:
        """Build compaction settings for an AG-UI request.

        ``enabled`` comes from the compaction configuration. The provider and
        model come from the request; blank or omitted values become ``None``
        so the registry applies its fallback chain.

        Parameters:
            request: Lightspeed options from the AG-UI request's
                ``forwardedProps``. Supplies the provider and model.

        Returns:
            Compaction settings whose ``enabled`` flag matches configuration.

        """
        return cls(
            enabled=configuration.compaction.enabled,
            model=request.model or None,
            provider=request.provider or None,
        )
