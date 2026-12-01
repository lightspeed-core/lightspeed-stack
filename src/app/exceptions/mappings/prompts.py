"""Map prompt domain errors to OpenAPI HTTP error bodies."""

from collections.abc import Callable
from typing import Final

from fastapi import Request

from app.exceptions.base import module_exception_handler
from models.api.responses.error import (
    BadRequestResponse,
    NotFoundResponse,
    UnprocessableEntityResponse,
)
from models.api.responses.error.bases import AbstractErrorResponse
from prompts.exceptions import (
    InvalidPromptIdError,
    PromptError,
    PromptNotFoundError,
    PromptRenderError,
    PromptValidationError,
    PromptVersionNotFoundError,
)


def _prompt_not_found(_request: Request, exc: PromptNotFoundError) -> NotFoundResponse:
    """Build HTTP 404 when a prompt id does not exist."""
    return NotFoundResponse(resource="prompt", resource_id=exc.prompt_id)


def _prompt_version_not_found(
    _request: Request, exc: PromptVersionNotFoundError
) -> NotFoundResponse:
    """Build HTTP 404 when a catalog prompt version does not exist."""
    return NotFoundResponse.prompt_version(
        prompt_id=exc.prompt_id,
        version=exc.version,
    )


def _invalid_prompt_id(
    _request: Request, exc: InvalidPromptIdError
) -> BadRequestResponse:
    """Build HTTP 400 when a prompt id is not a valid identifier."""
    return BadRequestResponse(resource="prompt", resource_id=exc.prompt_id)


def _prompt_validation(
    _request: Request, exc: PromptValidationError
) -> UnprocessableEntityResponse:
    """Build HTTP 422 when prompt template or variables fail validation."""
    return UnprocessableEntityResponse(
        response="Invalid attribute value",
        cause=exc.reason,
    )


def _prompt_render(
    _request: Request, exc: PromptRenderError
) -> UnprocessableEntityResponse:
    """Build HTTP 422 when a stored prompt cannot be rendered."""
    return UnprocessableEntityResponse(
        response="Invalid attribute value",
        cause=exc.reason,
    )


PROMPT_HTTP_MAPPINGS: Final[
    dict[type[PromptError], Callable[..., AbstractErrorResponse]]
] = {
    PromptNotFoundError: _prompt_not_found,
    PromptVersionNotFoundError: _prompt_version_not_found,
    InvalidPromptIdError: _invalid_prompt_id,
    PromptValidationError: _prompt_validation,
    PromptRenderError: _prompt_render,
}

prompt_exception_handler = module_exception_handler(PROMPT_HTTP_MAPPINGS)
