"""Compaction settings for an agent."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from configuration import configuration
from models.api.requests import AGUIForwardedProps, QueryRequest


@dataclass
class CompactionSettings:
    """Settings for compaction."""

    provider: Optional[str] = None
    model: Optional[str] = None
    enabled: bool = True

    @classmethod
    def from_query_request(
        cls, request: QueryRequest  # pylint: disable=unused-argument
    ) -> CompactionSettings:
        """Build compaction settings from the loaded compaction configuration.

        The query does not select compaction. ``request`` is accepted so every
        setting is built the same way.

        Parameters:
            request: Incoming query. Compaction selection does not read it.

        Returns:
            Compaction settings whose ``enabled`` flag matches configuration.

        """
        model = request.model or configuration.inference.default_model
        provider = request.provider or configuration.inference.default_provider
        return cls(
            enabled=configuration.compaction.enabled,
            model=model,
            provider=provider,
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
