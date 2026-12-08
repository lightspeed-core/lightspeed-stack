"""Handler for listing cached inference catalog models from ProviderRegistry."""

from typing import Annotated, Optional

from fastapi import APIRouter, Query, Request
from fastapi.params import Depends
from opentelemetry import trace

from authentication import get_auth_dependency
from authentication.interface import AuthTuple
from authorization.middleware import authorize
from configuration import configuration
from log import get_logger
from models.api.responses.constants import UNAUTHORIZED_OPENAPI_EXAMPLES
from models.api.responses.error import (
    ForbiddenResponse,
    InternalServerErrorResponse,
    ServiceUnavailableResponse,
    UnauthorizedResponse,
)
from models.api.responses.successful import ModelsResponse
from models.common import CatalogModel
from models.config import Action
from providers.inference.registry import ProviderRegistry
from providers.inference.types import ModelType
from utils.endpoints import check_configuration_loaded
from utils.types import Responses

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)
router = APIRouter(tags=["models"])


models_responses: Responses = {
    200: ModelsResponse.openapi_response(),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    500: InternalServerErrorResponse.openapi_response(examples=["configuration"]),
    503: ServiceUnavailableResponse.openapi_response(examples=["kubernetes api"]),
}


@router.get("/models", responses=models_responses)
@authorize(Action.GET_MODELS)
async def models_endpoint_handler(
    request: Request,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
    model_type: Annotated[Optional[ModelType], Query()] = None,
) -> ModelsResponse:
    """Handle requests to the /models endpoint from the provider registry cache.

    Process GET requests to the /models endpoint, returning cached catalog
    rows from every inference provider. It is possible to specify "model_type"
    query parameter that is used as a filter. For example, if model type is set
    to "llm", only LLM models will be returned:

        curl http://localhost:8080/v1/models?model_type=llm

    The "model_type" query parameter is optional. When not specified, all models
    will be returned. The handler reads the process-wide registry cache only; it
    does not discover models, construct model instances, or call vendors.

    ### Parameters:
    - request: The incoming HTTP request (used by middleware).
    - auth: Authentication tuple from the auth dependency (used by middleware).
    - model_type: Optional filter to return only models matching this type.

    ### Raises:
    - HTTPException: with status 401 for unauthorized access.
    - HTTPException: with status 403 if permission is denied.
    - HTTPException: with status 422 if model_type parameter is
      improper.
    - HTTPException: with status 500 and a detail object containing `response`
      and `cause` when service configuration is wrong or incomplete.

    ### Returns:
    - ModelsResponse: An object containing the list of available models.
    """
    # Used only by the middleware
    _ = auth

    # Nothing interesting in the request
    _ = request

    with tracer.start_as_current_span("models.list") as span:
        check_configuration_loaded(configuration)

        parsed_models: list[CatalogModel] = []
        for provider in ProviderRegistry().list_providers():
            for model in provider.list_catalog_models(model_type=model_type):
                parsed_models.append(
                    CatalogModel(
                        identifier=model.name,
                        metadata=model.metadata,
                        api_model_type=model.model_type,
                        provider_id=provider.provider_id,
                        provider_resource_id=model.provider_model_id,
                        model_type=model.model_type,
                    )
                )

        logger.info("Returning %d cached catalog model(s)", len(parsed_models))
        span.set_attribute("models.count", len(parsed_models))
        return ModelsResponse(models=parsed_models)
