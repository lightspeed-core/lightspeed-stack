"""Exceptions raised by inference providers."""

from providers.inference.types import ModelType, ProviderId


class InferenceError(Exception):
    """Base class for inference errors translated at the HTTP boundary."""


class ModelNotAvailableError(InferenceError):
    """Raised when a requested model is not in the provider catalog."""

    def __init__(self, name: str, model_type: str, provider_id: str) -> None:
        """Initialize with the unavailable model identity.

        Args:
            name: Local catalog model name that was requested.
            model_type: Requested model type (llm, embedding, or rerank).
            provider_id: Provider that rejected the request.

        """
        super().__init__(
            f"Model {name!r} of type {model_type!r} is not available "
            f"for provider {provider_id!r}"
        )
        self.name = name
        self.model_type = model_type
        self.provider_id = provider_id


class ModelTypeNotSupportedError(InferenceError):
    """Raised when a provider cannot serve the requested model type."""

    def __init__(self, model_type: ModelType, provider_id: ProviderId) -> None:
        """Initialize with the unsupported capability and provider.

        Args:
            model_type: Model type the provider does not support.
            provider_id: Provider that rejected the request.

        """
        super().__init__(
            f"Model type {model_type!r} is not supported by provider {provider_id!r}"
        )
        self.model_type = model_type
        self.provider_id = provider_id


class ProviderNotFoundError(InferenceError):
    """Raised when no provider is registered for the requested ID."""

    def __init__(self, provider_id: ProviderId) -> None:
        """Initialize with the unknown provider ID.

        Args:
            provider_id: Local provider identifier from configuration.

        """
        super().__init__(f"Inference provider {provider_id!r} is not registered")
        self.provider_id = provider_id


class NoModelConfiguredError(InferenceError):
    """Raised when no model can be resolved after soft fallbacks."""

    def __init__(self, model_type: ModelType) -> None:
        """Initialize with the unresolved model capability.

        Args:
            model_type: Model type that could not be resolved.

        """
        super().__init__(
            f"No {model_type!r} model is configured or available in the catalog"
        )
        self.model_type = model_type


class DefaultModelNotAvailableError(Exception):
    """Raised when the configured default model is not in the registry."""

    def __init__(self, provider_id: ProviderId, model_id: str) -> None:
        """Initialize with the missing default model identity.

        Args:
            provider_id: Configured default provider ID.
            model_id: Configured default model name.

        """
        super().__init__(
            f"Configured default model {model_id!r} not found for provider "
            f"{provider_id!r} in the registry; aborting startup. Since 0.8 the "
            "service serves inference through inference.providers: declare the "
            "provider and the model there (a model listed under allowed_models, "
            "or discovered from the backend). See https://lightspeed-core.github.io"
            "/lightspeed-stack/migrations/v0.8.0.html"
            "#inference-providers-derived-at-start-declare-them-for-good"
        )
        self.provider_id = provider_id
        self.model_id = model_id


class ModelDiscoveryError(Exception):
    """Raised when a provider cannot discover available models."""

    def __init__(self, provider_id: ProviderId) -> None:
        """Initialize with the provider whose model discovery failed.

        Args:
            provider_id: Provider whose model discovery failed.

        """
        super().__init__(f"Failed to discover models for provider {provider_id!r}")
        self.provider_id = provider_id
