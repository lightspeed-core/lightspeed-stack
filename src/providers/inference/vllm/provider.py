"""vLLM runtime inference provider backed by Pydantic AI."""

from __future__ import annotations

from typing import Any

import httpx2
from openai import APIError
from pydantic_ai.embeddings import EmbeddingModel
from pydantic_ai.embeddings.openai import OpenAIEmbeddingModel
from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.vllm import VLLMProvider

from models.config import VllmInferenceProviderEntry
from providers.inference.base import InferenceProvider
from providers.inference.catalog import CatalogModel, DiscoveredModel
from providers.inference.errors import ModelDiscoveryError
from providers.inference.model_type_inference import (
    infer_model_type_from_pai_known_names,
)
from providers.inference.types import ModelType
from providers.inference.vllm.auth import OAuthClientCredentialsAuth


class VllmInferenceProvider(
    InferenceProvider[VllmInferenceProviderEntry, VLLMProvider]
):
    """Inference provider for vLLM OpenAI-compatible HTTP APIs."""

    def _build_provider(self) -> VLLMProvider:
        """Build the Pydantic AI vLLM provider from configuration.

        With OAuth2 configured, the provider gets an HTTP client with the
        OAuth2 auth layer attached, which fetches and refreshes bearer
        tokens without a pod restart. Without OAuth2, the provider sends
        the optional API key directly.

        Returns:
            A Pydantic AI vLLM provider using the configured base URL and
            either OAuth2 or the optional API key.

        """
        config = self._entry.config
        if config.oauth is not None:
            return VLLMProvider(
                base_url=config.base_url,
                http_client=httpx2.AsyncClient(
                    auth=OAuthClientCredentialsAuth(self.provider_id, config.oauth)
                ),
            )
        api_key = (
            config.api_key.get_secret_value() if config.api_key is not None else None
        )
        return VLLMProvider(api_key=api_key, base_url=config.base_url)

    async def _discover_models(self) -> list[DiscoveredModel]:
        """List models from the vLLM OpenAI-compatible models endpoint.

        Returns:
            Discovered models with inferred types, before allow-list filtering.

        Raises:
            ModelDiscoveryError: If the vLLM models API fails. With
                OAuth2, this includes a failed token request.

        """
        try:
            response = await self._get_provider.client.models.list()
        except APIError as exc:
            raise ModelDiscoveryError(self.provider_id) from exc
        return [
            DiscoveredModel(
                provider_model_id=model.id,
                model_type=self._infer_model_type(model.id),
            )
            for model in response.data
        ]

    def _create_llm(self, model: CatalogModel) -> Model:
        """Create a Chat Completions model for a catalog entry.

        Args:
            model: Catalog entry describing the LLM to instantiate.

        Returns:
            A Pydantic AI OpenAI chat model bound to this provider.

        """
        return OpenAIChatModel(
            model.provider_model_id,
            provider=self._get_provider,
        )

    def _create_embedding(self, model: CatalogModel) -> EmbeddingModel:
        """Create an embedding model for a catalog entry.

        Args:
            model: Catalog entry describing the embedding model to instantiate.

        Returns:
            A Pydantic AI OpenAI embedding model bound to this provider.

        """
        return OpenAIEmbeddingModel(
            model.provider_model_id,
            provider=self._get_provider,
        )

    def _infer_model_type(
        self,
        provider_model_id: str,
        **kwargs: Any,
    ) -> ModelType:
        """Infer model type from Pydantic AI known LLM and embedding names.

        Args:
            provider_model_id: Model id from vLLM or from an allow-list entry.
            **kwargs: Unused; accepted for base-class compatibility.

        Returns:
            embedding when the id is a known embedding model, otherwise llm.

        """
        _ = kwargs
        return infer_model_type_from_pai_known_names(provider_model_id) or "llm"
