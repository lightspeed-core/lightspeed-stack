"""Map inference provider domain errors to OpenAPI HTTP error bodies."""

from collections.abc import Callable
from typing import Final

from fastapi import Request

from app.exceptions.base import module_exception_handler
from models.api.responses.error import NotFoundResponse, UnprocessableEntityResponse
from models.api.responses.error.bases import AbstractErrorResponse
from providers.inference.errors import (
    InferenceError,
    ModelNotAvailableError,
    ModelTypeNotSupportedError,
    NoModelConfiguredError,
    ProviderNotFoundError,
)


def _provider_not_found(
    _request: Request, exc: ProviderNotFoundError
) -> NotFoundResponse:
    """Build HTTP 404 when an inference provider id is not registered."""
    return NotFoundResponse(resource="provider", resource_id=exc.provider_id)


def _model_not_available(
    _request: Request, exc: ModelNotAvailableError
) -> NotFoundResponse:
    """Build HTTP 404 when a model is not in the provider catalog."""
    return NotFoundResponse(resource="model", resource_id=exc.name)


def _no_model_configured(
    _request: Request, exc: NoModelConfiguredError
) -> NotFoundResponse:
    """Build HTTP 404 when no model of the requested type can be resolved."""
    _ = exc
    return NotFoundResponse(resource="model", resource_id=None)


def _model_type_not_supported(
    _request: Request, exc: ModelTypeNotSupportedError
) -> UnprocessableEntityResponse:
    """Build HTTP 422 when a provider cannot serve the requested model type."""
    return UnprocessableEntityResponse(
        response="Model type not supported",
        cause=str(exc),
    )


INFERENCE_HTTP_MAPPINGS: Final[
    dict[type[InferenceError], Callable[..., AbstractErrorResponse]]
] = {
    ProviderNotFoundError: _provider_not_found,
    ModelNotAvailableError: _model_not_available,
    NoModelConfiguredError: _no_model_configured,
    ModelTypeNotSupportedError: _model_type_not_supported,
}

inference_exception_handler = module_exception_handler(INFERENCE_HTTP_MAPPINGS)
