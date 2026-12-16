"""Map agent output contract domain errors to OpenAPI HTTP error bodies."""

from collections.abc import Callable
from typing import Final

from fastapi import Request

from agent.types.errors.output import AgentOutputError, InvalidTextFormatError
from app.exceptions.base import module_exception_handler
from models.api.responses.error import UnprocessableEntityResponse
from models.api.responses.error.bases import AbstractErrorResponse


def _invalid_text_format(
    _request: Request, exc: InvalidTextFormatError
) -> UnprocessableEntityResponse:
    """Build HTTP 422 when text.format cannot start a Responses run."""
    return UnprocessableEntityResponse(
        response="Invalid text.format",
        cause=exc.cause,
    )


AGENT_OUTPUT_HTTP_MAPPINGS: Final[
    dict[type[AgentOutputError], Callable[..., AbstractErrorResponse]]
] = {
    InvalidTextFormatError: _invalid_text_format,
}

agent_output_exception_handler = module_exception_handler(AGENT_OUTPUT_HTTP_MAPPINGS)
