"""Map knowledge domain errors to OpenAPI HTTP error bodies."""

from collections.abc import Callable
from typing import Final

from fastapi import Request

from app.exceptions.base import module_exception_handler
from knowledge.errors import KnowledgeError, KnowledgeSourceNotFoundError
from models.api.responses.error import NotFoundResponse
from models.api.responses.error.bases import AbstractErrorResponse


def _knowledge_source_not_found(
    _request: Request, exc: KnowledgeSourceNotFoundError
) -> NotFoundResponse:
    """Build HTTP 404 when a knowledge source id is not registered."""
    return NotFoundResponse(resource="rag", resource_id=exc.name)


KNOWLEDGE_HTTP_MAPPINGS: Final[
    dict[type[KnowledgeError], Callable[..., AbstractErrorResponse]]
] = {
    KnowledgeSourceNotFoundError: _knowledge_source_not_found,
}

knowledge_exception_handler = module_exception_handler(KNOWLEDGE_HTTP_MAPPINGS)
