"""Handler for REST API calls to list and retrieve available RAGs.

RAG identifiers come from the process knowledge-source registry. Each
configured BYOK store and OKP source is registered under its ``rag_id``.
"""

from typing import Annotated, Final

from fastapi import APIRouter, HTTPException, Request
from fastapi.params import Depends
from opentelemetry import trace

from authentication import get_auth_dependency
from authentication.interface import AuthTuple
from authorization.middleware import authorize
from configuration import configuration
from knowledge.errors import KnowledgeSourceNotFoundError
from knowledge.registry import KnowledgeSourceRegistry
from log import get_logger
from models.api.responses.constants import UNAUTHORIZED_OPENAPI_EXAMPLES
from models.api.responses.error import (
    ForbiddenResponse,
    InternalServerErrorResponse,
    NotFoundResponse,
    ServiceUnavailableResponse,
    UnauthorizedResponse,
)
from models.api.responses.successful import (
    RAGInfoResponse,
    RAGListResponse,
)
from models.config import Action
from utils.endpoints import check_configuration_loaded
from utils.types import Responses

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)
router = APIRouter(tags=["rags"])

# Knowledge sources do not record when a store was created or how many bytes
# it occupies. The response model still requires both integers.
_UNTRACKED_TIMESTAMP: Final[int] = 0
_UNTRACKED_USAGE_BYTES: Final[int] = 0

rags_responses: Responses = {
    200: RAGListResponse.openapi_response(),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    500: InternalServerErrorResponse.openapi_response(examples=["configuration"]),
    503: ServiceUnavailableResponse.openapi_response(examples=["kubernetes api"]),
}

rag_responses: Responses = {
    200: RAGInfoResponse.openapi_response(),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    404: NotFoundResponse.openapi_response(examples=["rag"]),
    500: InternalServerErrorResponse.openapi_response(examples=["configuration"]),
    503: ServiceUnavailableResponse.openapi_response(examples=["kubernetes api"]),
}


@router.get("/rags", responses=rags_responses)
@authorize(Action.LIST_RAGS)
async def rags_endpoint_handler(
    request: Request,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
) -> RAGListResponse:
    """
    List all available RAGs.

    Identifiers are the names of knowledge sources registered at startup.

    ### Parameters:
    - request: The incoming HTTP request (used by middleware).
    - auth: Authentication tuple from the auth dependency (used by middleware).

    ### Raises:
    - HTTPException: with status 401 for unauthorized access.
    - HTTPException: with status 403 if permission is denied.
    - HTTPException: with status 500 and a detail object containing `response`
      and `cause` when service configuration is wrong or incomplete.
    - HTTPException: with status 503 and a detail object containing `response`
      and `cause` when unable to connect to the Kubernetes API.

    ### Returns:
    - RAGListResponse: List of RAG identifiers.
    """
    # Used only by the middleware
    _ = auth

    # Nothing interesting in the request
    _ = request

    with tracer.start_as_current_span("rags.list") as span:
        check_configuration_loaded(configuration)

        sources = KnowledgeSourceRegistry().list_sources()
        rag_ids = [source.name for source in sources]
        logger.info("List of rags: %d", len(rag_ids))

        span.set_attribute("rags.count", len(rag_ids))
        return RAGListResponse(rags=rag_ids)


@router.get("/rags/{rag_id}", responses=rag_responses)
@authorize(Action.GET_RAG)
async def get_rag_endpoint_handler(
    request: Request,
    rag_id: str,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
) -> RAGInfoResponse:
    """Retrieve a single RAG identified by its unique ID.

    Accepts a configured ``rag_id`` or that store's ``vector_db_id``. The
    description is taken from the registered knowledge source.

    ### Parameters:
    - request: The incoming HTTP request (used by middleware).
    - rag_id: Configured RAG id or vector store id.
    - auth: Authentication tuple from the auth dependency (used by middleware).

    ### Raises:
    - HTTPException: with status 401 for unauthorized access.
    - HTTPException: with status 403 if permission is denied.
    - HTTPException: with status 404 if rag_id is not found.
    - HTTPException: with status 500 and a detail object containing `response`
      and `cause` when service configuration is wrong or incomplete.
    - HTTPException: with status 503 and a detail object containing `response`
      and `cause` when unable to connect to the Kubernetes API.

    ### Returns:
    - RAGInfoResponse: A single RAG's details.
    """
    # Used only by the middleware
    _ = auth

    # Nothing interesting in the request
    _ = request

    with tracer.start_as_current_span("rags.get") as span:
        check_configuration_loaded(configuration)

        # Sources are registered under rag_id. A vector_db_id is translated
        # when that id is not itself a registered source name.
        registry = KnowledgeSourceRegistry()
        source_name = rag_id
        if registry.find_source(rag_id) is None:
            source_name = configuration.rag_id_mapping.get(rag_id, rag_id)
        try:
            source = registry.get_source(source_name)
        except KnowledgeSourceNotFoundError as error:
            logger.error("RAG not found: %s", rag_id)
            span.set_attribute("rags.found", False)
            response = NotFoundResponse(resource="rag", resource_id=rag_id)
            raise HTTPException(**response.model_dump()) from error

        readiness = await source.readiness()
        if readiness.status != "ready":
            logger.warning(
                "Knowledge source %s is %s: %s",
                source.name,
                readiness.status,
                readiness.message,
            )
        info = RAGInfoResponse(
            id=source.name,
            name=source.name,
            created_at=_UNTRACKED_TIMESTAMP,
            last_active_at=None,
            expires_at=None,
            object="vector_store",
            status=readiness.status,
            usage_bytes=_UNTRACKED_USAGE_BYTES,
        )
        span.set_attribute("rags.found", True)
        return info
