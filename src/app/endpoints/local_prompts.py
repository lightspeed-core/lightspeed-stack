"""Handler for REST API calls to manage locally stored prompt templates.

Uses the internal ``prompts`` store. Handlers mirror ``/v1/prompts`` and will
replace ``prompts`` (OGX) in ``app.routers`` once wired to responses and e2e
tests cut over.
"""

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool

from authentication import get_auth_dependency
from authentication.interface import AuthTuple
from authorization.middleware import authorize
from configuration import configuration
from models.api.requests import PromptCreateRequest, PromptUpdateRequest
from models.api.responses.constants import UNAUTHORIZED_OPENAPI_EXAMPLES
from models.api.responses.error import (
    BadRequestResponse,
    ForbiddenResponse,
    InternalServerErrorResponse,
    NotFoundResponse,
    ServiceUnavailableResponse,
    UnauthorizedResponse,
    UnprocessableEntityResponse,
)
from models.api.responses.successful import (
    PromptDeleteResponse,
    PromptResourceResponse,
    PromptsListResponse,
)
from models.config import Action
from prompts.ids import validate_prompt_id
from prompts.store import (
    create_prompt,
    delete_prompt,
    get_prompt,
    list_prompts,
    update_prompt,
)
from utils.endpoints import check_configuration_loaded
from utils.types import Responses

router = APIRouter(tags=["prompts"])


prompt_create_responses: Responses = {
    200: PromptResourceResponse.openapi_response(),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint", "prompt manage"]),
    422: UnprocessableEntityResponse.openapi_response(examples=["invalid value"]),
    500: InternalServerErrorResponse.openapi_response(
        examples=["configuration", "database"]
    ),
    503: ServiceUnavailableResponse.openapi_response(examples=["kubernetes api"]),
}

prompt_list_responses: Responses = {
    200: PromptsListResponse.openapi_response(),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint", "prompt read"]),
    500: InternalServerErrorResponse.openapi_response(
        examples=["configuration", "database"]
    ),
    503: ServiceUnavailableResponse.openapi_response(examples=["kubernetes api"]),
}

prompt_get_responses: Responses = {
    200: PromptResourceResponse.openapi_response(),
    400: BadRequestResponse.openapi_response(examples=["prompt_id"]),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint", "prompt read"]),
    404: NotFoundResponse.openapi_response(examples=["prompt", "prompt version"]),
    500: InternalServerErrorResponse.openapi_response(
        examples=["configuration", "database"]
    ),
    503: ServiceUnavailableResponse.openapi_response(examples=["kubernetes api"]),
}

prompt_update_responses: Responses = {
    200: PromptResourceResponse.openapi_response(),
    400: BadRequestResponse.openapi_response(examples=["prompt_id"]),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint", "prompt manage"]),
    404: NotFoundResponse.openapi_response(examples=["prompt"]),
    422: UnprocessableEntityResponse.openapi_response(examples=["invalid value"]),
    500: InternalServerErrorResponse.openapi_response(
        examples=["configuration", "database"]
    ),
    503: ServiceUnavailableResponse.openapi_response(examples=["kubernetes api"]),
}

prompt_delete_responses: Responses = {
    200: PromptDeleteResponse.openapi_response(),
    400: BadRequestResponse.openapi_response(examples=["prompt_id"]),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint", "prompt manage"]),
    500: InternalServerErrorResponse.openapi_response(
        examples=["configuration", "database"]
    ),
    503: ServiceUnavailableResponse.openapi_response(examples=["kubernetes api"]),
}


@router.post("/prompts", responses=prompt_create_responses)
@authorize(Action.MANAGE_PROMPTS)
async def create_prompt_handler(
    request: Request,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
    body: PromptCreateRequest,
) -> PromptResourceResponse:
    r"""
    Handle requests to the POST /prompts endpoint.

    Process requests to create a stored prompt template. The body must include
    the prompt text and may include template variable names. For example:

        curl -X POST http://localhost:8080/v1/prompts \\
          -H 'Content-Type: application/json' \\
          -d '{"prompt": "Hello {{name}}", "variables": ["name"]}'

    ### Parameters:
    - request: The incoming HTTP request (used by middleware).
    - auth: Authentication tuple from the auth dependency (used by middleware).
    - body: Prompt creation parameters.

    ### Raises:
    - HTTPException: with status 401 for unauthorized access.
    - HTTPException: with status 403 if permission is denied.
    - HTTPException: with status 422 if the request body is improper.
    - HTTPException: with status 500 and a detail object containing `response`
      and `cause` when service configuration is wrong or incomplete.

    ### Returns:
    - PromptResourceResponse: The created prompt.
    """
    _ = auth
    _ = request
    check_configuration_loaded(configuration)

    created = await run_in_threadpool(
        create_prompt,
        name="",
        template=body.prompt,
        variables=body.variables or [],
    )
    return PromptResourceResponse(
        prompt_id=created.prompt_id,
        version=created.version,
        is_default=True,
        prompt=created.template,
        variables=created.variables,
    )


@router.get("/prompts", responses=prompt_list_responses)
@authorize(Action.READ_PROMPTS)
async def list_prompts_handler(
    request: Request,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
) -> PromptsListResponse:
    """
    Handle requests to the GET /prompts endpoint.

    Process GET requests that list stored prompt templates. For example:

        curl http://localhost:8080/v1/prompts

    ### Parameters:
    - request: The incoming HTTP request (used by middleware).
    - auth: Authentication tuple from the auth dependency (used by middleware).

    ### Raises:
    - HTTPException: with status 401 for unauthorized access.
    - HTTPException: with status 403 if permission is denied.
    - HTTPException: with status 500 and a detail object containing `response`
      and `cause` when service configuration is wrong or incomplete.

    ### Returns:
    - PromptsListResponse: An object containing the list of prompts.
    """
    _ = auth
    _ = request
    check_configuration_loaded(configuration)

    items = await run_in_threadpool(list_prompts)
    return PromptsListResponse(
        data=[
            PromptResourceResponse(
                prompt_id=v.prompt_id,
                version=v.version,
                is_default=True,
                prompt=v.template,
                variables=v.variables,
            )
            for v in items
        ]
    )


@router.get("/prompts/{prompt_id}", responses=prompt_get_responses)
@authorize(Action.READ_PROMPTS)
async def get_prompt_handler(
    request: Request,
    prompt_id: str,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
    version: Optional[int] = None,
) -> PromptResourceResponse:
    """
    Handle requests to the GET /prompts/{prompt_id} endpoint.

    Process GET requests to retrieve a single prompt by identifier. The
    ``version`` query parameter is optional; when omitted, the default version
    is returned. For example:

        curl http://localhost:8080/v1/prompts/pmpt_abc123?version=1

    ### Parameters:
    - request: The incoming HTTP request (used by middleware).
    - prompt_id: The prompt identifier.
    - auth: Authentication tuple from the auth dependency (used by middleware).
    - version: Optional version number (default when omitted).

    ### Raises:
    - HTTPException: with status 401 for unauthorized access.
    - HTTPException: with status 403 if permission is denied.
    - HTTPException: with status 404 if prompt is not found.
    - HTTPException: with status 500 and a detail object containing `response`
      and `cause` when service configuration is wrong or incomplete.

    ### Returns:
    - PromptResourceResponse: The requested prompt object.
    """
    _ = auth
    _ = request
    check_configuration_loaded(configuration)
    validate_prompt_id(prompt_id)

    retrieved = await run_in_threadpool(get_prompt, prompt_id, version)
    return PromptResourceResponse(
        prompt_id=retrieved.prompt_id,
        version=retrieved.version,
        is_default=version is None,
        prompt=retrieved.template,
        variables=retrieved.variables,
    )


@router.put("/prompts/{prompt_id}", responses=prompt_update_responses)
@authorize(Action.MANAGE_PROMPTS)
async def update_prompt_handler(
    request: Request,
    prompt_id: str,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
    body: PromptUpdateRequest,
) -> PromptResourceResponse:
    r"""
    Handle requests to the PUT /prompts/{prompt_id} endpoint.

    Process requests to update a stored prompt by creating a new immutable
    version. The body includes the new text and optional fields such as
    ``set_as_default`` and ``variables``. For example:

        curl -X PUT http://localhost:8080/v1/prompts/pmpt_abc123 \\
          -H 'Content-Type: application/json' \\
          -d '{"prompt": "Hi", "version": 1, "set_as_default": true}'

    ### Parameters:
    - request: The incoming HTTP request (used by middleware).
    - prompt_id: The prompt identifier.
    - auth: Authentication tuple from the auth dependency (used by middleware).
    - body: Prompt update parameters.

    ### Raises:
    - HTTPException: with status 400 when request format is not valid.
    - HTTPException: with status 401 for unauthorized access.
    - HTTPException: with status 403 if permission is denied.
    - HTTPException: with status 404 if prompt is not found.
    - HTTPException: with status 422 if request payload is corrupted.
    - HTTPException: with status 500 and a detail object containing `response`
      and `cause` when service configuration is wrong or incomplete.

    ### Returns:
    - PromptResourceResponse: The updated prompt object.
    """
    _ = auth
    _ = request
    check_configuration_loaded(configuration)
    validate_prompt_id(prompt_id)

    is_default = bool(body.set_as_default)
    updated = await run_in_threadpool(
        update_prompt,
        prompt_id,
        body.prompt,
        body.variables or [],
        default=is_default,
    )
    return PromptResourceResponse(
        prompt_id=updated.prompt_id,
        version=updated.version,
        is_default=is_default,
        prompt=updated.template,
        variables=updated.variables,
    )


@router.delete("/prompts/{prompt_id}", responses=prompt_delete_responses)
@authorize(Action.MANAGE_PROMPTS)
async def delete_prompt_handler(
    request: Request,
    prompt_id: str,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
) -> PromptDeleteResponse:
    """
    Handle requests to the DELETE /prompts/{prompt_id} endpoint.

    Process requests to delete a stored prompt. The response always uses HTTP
    200 with a JSON body indicating whether the deletion succeeded (same
    pattern as deleting a conversation in ``/v2``). For example:

        curl -X DELETE http://localhost:8080/v1/prompts/pmpt_abc123

    When the prompt does not exist, the response still returns 200 with
    ``deleted`` set to false in the body.

    ### Parameters:
    - request: The incoming HTTP request (used by middleware).
    - prompt_id: The prompt identifier.
    - auth: Authentication tuple from the auth dependency (used by middleware).

    ### Raises:
    - HTTPException: with status 401 for unauthorized access.
    - HTTPException: with status 403 if permission is denied.
    - HTTPException: with status 500 and a detail object containing `response`
      and `cause` when service configuration is wrong or incomplete.

    ### Returns:
    - PromptDeleteResponse: An object describing whether the prompt was
      deleted and a human-readable message.
    """
    _ = auth
    _ = request
    check_configuration_loaded(configuration)
    validate_prompt_id(prompt_id)

    deleted = await run_in_threadpool(delete_prompt, prompt_id)
    return PromptDeleteResponse(deleted=deleted, prompt_id=prompt_id)
