"""Map AG-UI domain errors to OpenAPI HTTP error bodies."""

from collections.abc import Callable
from typing import Final

from fastapi import Request

from agui.errors import (
    AGUIError,
    RunIdConflictError,
    RunThreadMismatchError,
    ServerModeUnavailableError,
)
from app.exceptions.base import module_exception_handler
from models.api.responses.error import ConflictResponse, UnprocessableEntityResponse
from models.api.responses.error.bases import AbstractErrorResponse


def _server_mode_unavailable(
    _request: Request, _exc: ServerModeUnavailableError
) -> UnprocessableEntityResponse:
    """Build HTTP 422 when server mode is requested without step persistence."""
    return UnprocessableEntityResponse.server_mode_unavailable()


def _run_id_conflict(_request: Request, exc: RunIdConflictError) -> ConflictResponse:
    """Build HTTP 409 when a client run id is already in use."""
    return ConflictResponse.run_id(exc.run_id)


def _run_thread_mismatch(
    _request: Request, exc: RunThreadMismatchError
) -> ConflictResponse:
    """Build HTTP 409 when a thread cannot continue from the parent run."""
    return ConflictResponse.run_thread(str(exc))


AGUI_HTTP_MAPPINGS: Final[
    dict[type[AGUIError], Callable[..., AbstractErrorResponse]]
] = {
    ServerModeUnavailableError: _server_mode_unavailable,
    RunIdConflictError: _run_id_conflict,
    RunThreadMismatchError: _run_thread_mismatch,
}

agui_exception_handler = module_exception_handler(AGUI_HTTP_MAPPINGS)
