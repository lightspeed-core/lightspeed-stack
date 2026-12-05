"""Factory for building compaction capabilities."""

from typing import Optional

from pydantic_ai_harness.compaction import TieredCompaction

from agent.types.settings import CompactionSettings
from configuration import configuration
from providers.inference.errors import (
    ModelNotAvailableError,
    ModelTypeNotSupportedError,
    NoModelConfiguredError,
    ProviderNotFoundError,
)
from providers.inference.registry import ProviderRegistry
from utils.context_window import resolve_context_window
from utils.tiered_compaction import build_tiered_compaction


class CompactionFactory:  # pylint: disable=too-few-public-methods
    """Factory for building compaction capabilities."""

    @staticmethod
    def build_capability(settings: CompactionSettings) -> Optional[TieredCompaction]:
        """Build a tiered compaction capability from compaction settings.

        Disabled settings and models that cannot be resolved produce no
        capability. The summarizer provider and model are picked by
        :meth:`ProviderRegistry.resolve_llm_ids` from ``settings.provider`` and
        ``settings.model`` (either may be ``None``), the same way the agent's
        model is picked. The tier thresholds come from the loaded compaction
        configuration, and the context window the tiers size against is
        resolved for the summarizer model the registry picked.

        Parameters:
            settings: Compaction settings, including whether compaction is
                enabled and which provider and model the client requested.

        Returns:
            A tiered compaction capability, or ``None`` when compaction is
            disabled or the summarizer model cannot be resolved.

        """
        if not settings.enabled:
            return None

        registry = ProviderRegistry()
        try:
            provider_id, model_id = registry.resolve_llm_ids(
                settings.provider, settings.model
            )
            model = registry.resolve_model_instance("llm", provider_id, model_id)
        except (
            ProviderNotFoundError,
            ModelNotAvailableError,
            ModelTypeNotSupportedError,
            NoModelConfiguredError,
        ):
            return None

        # The window sizes every tier (LCORE-4764): catalog metadata first, then
        # the configured map, then the bundled model data, then the default.
        context_window = resolve_context_window(
            f"{provider_id}/{model_id}", configuration.inference
        )

        return build_tiered_compaction(configuration.compaction, model, context_window)
