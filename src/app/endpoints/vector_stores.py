"""Handlers for vector stores and files backed by dynamic knowledge sources.

Each vector store is a knowledge source named ``dynamic-<name>`` inside the
single database configured by ``rag.dynamic``. Uploaded file bytes live in
the service database. ``provider_id`` and ``chunking_strategy`` are accepted
and ignored.
"""

import asyncio
import inspect
import os
from functools import lru_cache
from typing import Annotated, Any, NoReturn

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status

from authentication import get_auth_dependency
from authentication.interface import AuthTuple
from authorization.middleware import authorize
from configuration import configuration
from constants import DEFAULT_MAX_FILE_UPLOAD_SIZE
from files.exceptions import StoredFileNotFoundError
from files.store import load_file, remove_file, save_file
from knowledge.errors import (
    DuplicateKnowledgeSourceError,
    DynamicStoreExistsError,
)
from knowledge.names import DYNAMIC_SOURCE_PREFIX, dynamic_source_name
from knowledge.registry import KnowledgeSourceRegistry
from knowledge.sources.faiss import FaissKnowledgeSource
from knowledge.sources.pgvector import PgVectorKnowledgeSource, dynamic_pg_pool
from knowledge.sources.utils import embedder_for_model
from knowledge.types import KnowledgeDocument, VectorStoreDetails
from log import get_logger
from models.api.requests import (
    VectorStoreCreateRequest,
    VectorStoreFileCreateRequest,
    VectorStoreUpdateRequest,
)
from models.api.responses.constants import UNAUTHORIZED_OPENAPI_EXAMPLES
from models.api.responses.error import (
    ConflictResponse,
    FileTooLargeResponse,
    ForbiddenResponse,
    InternalServerErrorResponse,
    NotFoundResponse,
    ServiceUnavailableResponse,
    TooManyConcurrentRequestsResponse,
    UnauthorizedResponse,
)
from models.api.responses.error.bases import AbstractErrorResponse
from models.api.responses.successful import (
    FileResponse,
    VectorStoreDeleteResponse,
    VectorStoreFileDeleteResponse,
    VectorStoreFileResponse,
    VectorStoreFilesListResponse,
    VectorStoreResponse,
    VectorStoresListResponse,
)
from models.config import Action, DynamicRagConfiguration
from utils.endpoints import check_configuration_loaded
from utils.types import Responses

logger = get_logger(__name__)
router = APIRouter(tags=["vector-stores"])


@lru_cache(maxsize=1)
def _get_file_upload_semaphore() -> asyncio.Semaphore:
    """Build the file upload concurrency semaphore, sized from configuration."""
    return asyncio.Semaphore(
        configuration.service_configuration.max_concurrent_file_uploads
    )


@lru_cache(maxsize=1)
def _get_vector_store_attach_semaphore() -> asyncio.Semaphore:
    """Build the vector store attach concurrency semaphore, sized from configuration."""
    return asyncio.Semaphore(
        configuration.service_configuration.max_concurrent_vector_store_attaches
    )


vector_stores_list_responses: Responses = {
    200: VectorStoresListResponse.openapi_response(),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    500: InternalServerErrorResponse.openapi_response(examples=["configuration"]),
    503: ServiceUnavailableResponse.openapi_response(
        examples=["OGX", "kubernetes api"]
    ),
}

vector_store_responses: Responses = {
    200: VectorStoreResponse.openapi_response(),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    404: NotFoundResponse.openapi_response(examples=["vector store"]),
    500: InternalServerErrorResponse.openapi_response(examples=["configuration"]),
    503: ServiceUnavailableResponse.openapi_response(
        examples=["OGX", "kubernetes api"]
    ),
}

file_responses: Responses = {
    200: FileResponse.openapi_response(),
    413: FileTooLargeResponse.openapi_response(),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    429: TooManyConcurrentRequestsResponse.openapi_response(examples=["file upload"]),
    500: InternalServerErrorResponse.openapi_response(examples=["configuration"]),
    503: ServiceUnavailableResponse.openapi_response(
        examples=["OGX", "kubernetes api"]
    ),
}

vector_store_file_responses: Responses = {
    200: VectorStoreFileResponse.openapi_response(),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    404: NotFoundResponse.openapi_response(examples=["file"]),
    429: TooManyConcurrentRequestsResponse.openapi_response(
        examples=["vector store attach"]
    ),
    500: InternalServerErrorResponse.openapi_response(examples=["configuration"]),
    503: ServiceUnavailableResponse.openapi_response(
        examples=["OGX", "kubernetes api"]
    ),
}

vector_store_files_list_responses: Responses = {
    200: VectorStoreFilesListResponse.openapi_response(),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    404: NotFoundResponse.openapi_response(examples=["vector store"]),
    500: InternalServerErrorResponse.openapi_response(examples=["configuration"]),
    503: ServiceUnavailableResponse.openapi_response(
        examples=["OGX", "kubernetes api"]
    ),
}

vector_store_delete_responses: Responses = {
    200: VectorStoreDeleteResponse.openapi_response(),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    500: InternalServerErrorResponse.openapi_response(examples=["configuration"]),
    503: ServiceUnavailableResponse.openapi_response(
        examples=["OGX", "kubernetes api"]
    ),
}

vector_store_file_delete_responses: Responses = {
    200: VectorStoreFileDeleteResponse.openapi_response(),
    401: UnauthorizedResponse.openapi_response(examples=UNAUTHORIZED_OPENAPI_EXAMPLES),
    403: ForbiddenResponse.openapi_response(examples=["endpoint"]),
    500: InternalServerErrorResponse.openapi_response(examples=["configuration"]),
    503: ServiceUnavailableResponse.openapi_response(
        examples=["OGX", "kubernetes api"]
    ),
}


def _raise(error: AbstractErrorResponse) -> NoReturn:
    """Raise ``error`` as an HTTP exception."""
    raise HTTPException(**error.model_dump())


def _bad_request(response: str, cause: str) -> None:
    """Raise a 400 with the public error shape."""
    _raise(
        AbstractErrorResponse(
            response=response,
            cause=cause,
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    )


def _dynamic_configuration() -> DynamicRagConfiguration:
    """Return ``rag.dynamic``, or 503 when runtime stores are not configured."""
    check_configuration_loaded(configuration)
    dynamic = configuration.rag.dynamic
    if dynamic is None:
        _raise(
            ServiceUnavailableResponse(
                backend_name="dynamic knowledge",
                cause="rag.dynamic is not configured.",
            )
        )
    return dynamic


def _dynamic_source(vector_store_id: str) -> Any:
    """Return the registered runtime source, or 404."""
    source = KnowledgeSourceRegistry().find_source(vector_store_id)
    if source is None or not vector_store_id.startswith(DYNAMIC_SOURCE_PREFIX):
        _raise(NotFoundResponse(resource="vector store", resource_id=vector_store_id))
    return source


def _check_embedding(
    body: VectorStoreCreateRequest, dynamic: DynamicRagConfiguration
) -> None:
    """Reject an embedding model or dimension that disagrees with configuration."""
    if (
        body.embedding_model is not None
        and body.embedding_model != dynamic.embedding_model
    ):
        _bad_request(
            "Embedding settings do not match rag.dynamic",
            f"embedding_model must be {dynamic.embedding_model!r}.",
        )
    if (
        body.embedding_dimension is not None
        and body.embedding_dimension != dynamic.embedding_dimension
    ):
        _bad_request(
            "Embedding settings do not match rag.dynamic",
            "embedding_dimension must be "
            f"{dynamic.embedding_dimension}, got {body.embedding_dimension}.",
        )


async def _create_source(
    body: VectorStoreCreateRequest, dynamic: DynamicRagConfiguration
) -> Any:
    """Create one empty runtime source for ``body.name``."""
    embedder = embedder_for_model(dynamic.embedding_model)
    settings = {"dimensions": dynamic.embedding_dimension}
    max_matches = configuration.rag.byok.max_chunks
    if dynamic.backend == "faiss":
        if not dynamic.db_path:
            _raise(
                ServiceUnavailableResponse(
                    backend_name="dynamic knowledge",
                    cause="rag.dynamic.db_path is not configured.",
                )
            )
        return FaissKnowledgeSource.create(
            dynamic.db_path,
            body.name,
            dimension=dynamic.embedding_dimension,
            embedder=embedder,
            embedding_settings=settings,
            max_matches=max_matches,
            score_threshold=dynamic.relevance_cutoff_score,
            score_multiplier=dynamic.score_multiplier,
            metadata=body.metadata,
        )
    pool = await dynamic_pg_pool(dynamic)
    return await PgVectorKnowledgeSource.create(
        body.name,
        dimension=dynamic.embedding_dimension,
        embedder=embedder,
        pool=pool,
        embedding_settings=settings,
        max_matches=max_matches,
        score_threshold=dynamic.relevance_cutoff_score,
        score_multiplier=dynamic.score_multiplier,
        metadata=body.metadata,
    )


async def _store_response(source: Any) -> VectorStoreResponse:
    """Build the public vector-store body from one runtime source."""
    details = await source.details()
    readiness = source.readiness()
    if inspect.isawaitable(readiness):
        readiness = await readiness
    store_status = "completed" if readiness.status == "ready" else readiness.status
    return _response_from_details(details, store_status)


def _response_from_details(
    details: VectorStoreDetails, store_status: str
) -> VectorStoreResponse:
    """Map one store record onto the HTTP response."""
    return VectorStoreResponse(
        id=details.id,
        name=details.name,
        created_at=details.created_at,
        last_active_at=details.last_active_at,
        expires_at=details.expires_at,
        status=store_status,
        usage_bytes=details.usage_bytes,
        metadata=details.metadata or None,
    )


async def _document_ids(source: Any) -> list[str]:
    """Return document ids from a sync or async source method."""
    listed = source.document_ids()
    if inspect.isawaitable(listed):
        listed = await listed
    return list(listed)


def _reject_oversized_upload(file_size: int) -> None:
    """Raise 413 when ``file_size`` exceeds the upload limit."""
    if file_size > DEFAULT_MAX_FILE_UPLOAD_SIZE:
        _raise(
            FileTooLargeResponse.exceeds_local_limit(
                file_size=file_size,
                max_size=DEFAULT_MAX_FILE_UPLOAD_SIZE,
            )
        )


def _content_length(request: Request) -> None:
    """Reject an upload whose Content-Length already exceeds the limit."""
    header = request.headers.get("content-length")
    if not header:
        return
    try:
        _reject_oversized_upload(int(header))
    except ValueError:
        return


@router.post("/vector-stores", responses=vector_store_responses)
@authorize(Action.MANAGE_VECTOR_STORES)
async def create_vector_store(
    request: Request,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
    body: VectorStoreCreateRequest,
) -> VectorStoreResponse:
    """Create a runtime vector store named ``dynamic-<name>``.

    Parameters:
        request: The incoming HTTP request.
        auth: Authentication tuple from the auth dependency.
        body: Vector store creation parameters. ``provider_id`` and
            ``chunking_strategy`` are ignored.

    Returns:
        The created vector store.

    Raises:
        HTTPException: 400 when the embedding settings disagree with
            ``rag.dynamic``, 409 when that name is already registered,
            503 when ``rag.dynamic`` is omitted.

    """
    _ = auth
    _ = request
    dynamic = _dynamic_configuration()
    _check_embedding(body, dynamic)
    source_id = dynamic_source_name(body.name)
    registry = KnowledgeSourceRegistry()
    if registry.find_source(source_id) is not None:
        _raise(_conflict_response(source_id))
    try:
        source = await _create_source(body, dynamic)
        registry.register(source)
    except (DynamicStoreExistsError, DuplicateKnowledgeSourceError):
        _raise(_conflict_response(source_id))
    return await _store_response(source)


def _conflict_response(source_id: str) -> ConflictResponse:
    """Build a 409 for ``source_id``."""
    return ConflictResponse(resource="vector store", resource_id=source_id)


@router.get("/vector-stores", responses=vector_stores_list_responses)
@authorize(Action.READ_VECTOR_STORES)
async def list_vector_stores(
    request: Request,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
) -> VectorStoresListResponse:
    """List runtime vector stores registered in this process.

    Parameters:
        request: The incoming HTTP request.
        auth: Authentication tuple from the auth dependency.

    Returns:
        Runtime stores only. Static ``rag_id`` values stay on ``/v1/rags``.

    """
    _ = auth
    _ = request
    check_configuration_loaded(configuration)
    data = []
    for source in KnowledgeSourceRegistry().list_sources():
        if source.name.startswith(DYNAMIC_SOURCE_PREFIX):
            data.append(await _store_response(source))
    return VectorStoresListResponse(data=data)


@router.get("/vector-stores/{vector_store_id}", responses=vector_store_responses)
@authorize(Action.READ_VECTOR_STORES)
async def get_vector_store(
    request: Request,
    vector_store_id: str,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
) -> VectorStoreResponse:
    """Return one runtime vector store.

    Parameters:
        request: The incoming HTTP request.
        vector_store_id: Public source name, ``dynamic-<name>``.
        auth: Authentication tuple from the auth dependency.

    Returns:
        The vector store.

    Raises:
        HTTPException: 404 when that id is not registered.

    """
    _ = auth
    _ = request
    check_configuration_loaded(configuration)
    return await _store_response(_dynamic_source(vector_store_id))


@router.put("/vector-stores/{vector_store_id}", responses=vector_store_responses)
@authorize(Action.MANAGE_VECTOR_STORES)
async def update_vector_store(
    request: Request,
    vector_store_id: str,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
    body: VectorStoreUpdateRequest,
) -> VectorStoreResponse:
    """Update a runtime vector store without re-embedding its chunks.

    A new name unregisters ``dynamic-<old>`` and registers ``dynamic-<new>``.
    Expiry and metadata are stored and do not rebuild the index.

    Parameters:
        request: The incoming HTTP request.
        vector_store_id: Public source name, ``dynamic-<name>``.
        auth: Authentication tuple from the auth dependency.
        body: Fields to update. At least one is required.

    Returns:
        The updated vector store.

    Raises:
        HTTPException: 404 when the store is missing, 409 when the new name
            is already registered.

    """
    _ = auth
    _ = request
    check_configuration_loaded(configuration)
    source = _dynamic_source(vector_store_id)
    if body.name is not None:
        await _rename_source(source, body.name)
    if body.expires_at is not None or body.metadata is not None:
        await source.update_details(
            expires_at=body.expires_at,
            metadata=body.metadata,
            update_expires=body.expires_at is not None,
        )
    return await _store_response(source)


async def _rename_source(source: Any, store_name: str) -> None:
    """Rename ``source`` and point the registry at the new id."""
    new_id = dynamic_source_name(store_name)
    registry = KnowledgeSourceRegistry()
    if new_id != source.name and registry.find_source(new_id) is not None:
        _raise(_conflict_response(new_id))
    previous = source.name
    try:
        await source.rename(store_name)
    except DynamicStoreExistsError:
        _raise(_conflict_response(new_id))
    if previous != source.name:
        registry.unregister(previous)
        registry.register(source)


@router.delete(
    "/vector-stores/{vector_store_id}",
    responses=vector_store_delete_responses,
)
@authorize(Action.MANAGE_VECTOR_STORES)
async def delete_vector_store(
    request: Request,
    vector_store_id: str,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
) -> VectorStoreDeleteResponse:
    """Delete one runtime vector store and leave the database in place.

    Parameters:
        request: The incoming HTTP request.
        vector_store_id: Public source name, ``dynamic-<name>``.
        auth: Authentication tuple from the auth dependency.

    Returns:
        ``deleted`` is false when the id is not registered.

    """
    _ = auth
    _ = request
    check_configuration_loaded(configuration)
    registry = KnowledgeSourceRegistry()
    source = registry.find_source(vector_store_id)
    if source is None or not vector_store_id.startswith(DYNAMIC_SOURCE_PREFIX):
        return VectorStoreDeleteResponse(deleted=False, vector_store_id=vector_store_id)
    await source.delete_store()
    registry.unregister(vector_store_id)
    return VectorStoreDeleteResponse(deleted=True, vector_store_id=vector_store_id)


@router.post("/files", responses=file_responses)
@authorize(Action.MANAGE_FILES)
async def create_file(
    request: Request,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
    file: UploadFile = File(...),
) -> FileResponse:
    """Upload a UTF-8 text file into the service database.

    Parameters:
        request: The incoming HTTP request.
        auth: Authentication tuple from the auth dependency.
        file: The file to upload.

    Returns:
        The stored file.

    Raises:
        HTTPException: 400 when the bytes are not UTF-8 text, 413 when the
            file exceeds the upload limit, 429 when the upload semaphore is
            full.

    """
    _ = auth
    check_configuration_loaded(configuration)
    _content_length(request)
    if file.size is not None:
        _reject_oversized_upload(file.size)
    upload_semaphore = _get_file_upload_semaphore()
    if upload_semaphore.locked():
        _raise(TooManyConcurrentRequestsResponse.file_upload())
    upload = file.file
    upload.seek(0, os.SEEK_END)
    file_size = upload.tell()
    upload.seek(0)
    _reject_oversized_upload(file_size)
    filename = file.filename or "uploaded_file"
    if not os.path.splitext(filename)[1]:
        filename = f"{filename}.txt"
    async with upload_semaphore:
        content = await file.read()
    _reject_oversized_upload(len(content))
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        _bad_request(
            "File is not UTF-8 text",
            "Uploaded files must be UTF-8 text.",
        )
    stored = save_file(filename, content)
    return FileResponse(
        id=stored.id,
        filename=stored.filename,
        bytes=stored.byte_count,
        created_at=stored.created_at,
        purpose=stored.purpose,
        object="file",
    )


@router.post(
    "/vector-stores/{vector_store_id}/files", responses=vector_store_file_responses
)
@authorize(Action.MANAGE_VECTOR_STORES)
async def add_file_to_vector_store(
    request: Request,
    vector_store_id: str,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
    body: VectorStoreFileCreateRequest,
) -> VectorStoreFileResponse:
    """Chunk and embed a stored file into one runtime vector store.

    Parameters:
        request: The incoming HTTP request.
        vector_store_id: Public source name, ``dynamic-<name>``.
        auth: Authentication tuple from the auth dependency.
        body: File to attach. ``chunking_strategy`` is ignored.

    Returns:
        The attached file. When configured, the file row is deleted after
        a successful attach and kept when the attach fails.

    Raises:
        HTTPException: 404 when the store or file is missing, 429 when the
            attach semaphore is full, 503 when ``rag.dynamic`` is omitted.

    """
    _ = auth
    _ = request
    _dynamic_configuration()
    attach_semaphore = _get_vector_store_attach_semaphore()
    if attach_semaphore.locked():
        _raise(TooManyConcurrentRequestsResponse.vector_store_attach())
    source = _dynamic_source(vector_store_id)
    try:
        stored = load_file(body.file_id)
    except StoredFileNotFoundError:
        _raise(NotFoundResponse(resource="file", resource_id=body.file_id))
    text = stored.content.decode("utf-8")
    document = KnowledgeDocument(content=text, url=stored.filename, id=stored.id)
    async with attach_semaphore:
        await source.add_document(document)
    _delete_file_after_attach(stored.id)
    return VectorStoreFileResponse(
        id=stored.id,
        vector_store_id=vector_store_id,
        status="completed",
        attributes=body.attributes,
        last_error=None,
        object="vector_store.file",
    )


def _delete_file_after_attach(file_id: str) -> None:
    """Delete the file row when configuration asks for that after a successful attach."""
    if configuration.service_configuration.delete_file_after_vector_store_attach:
        remove_file(file_id)


@router.get(
    "/vector-stores/{vector_store_id}/files",
    responses=vector_store_files_list_responses,
)
@authorize(Action.READ_VECTOR_STORES)
async def list_vector_store_files(
    request: Request,
    vector_store_id: str,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
) -> VectorStoreFilesListResponse:
    """List files attached to one runtime vector store.

    Parameters:
        request: The incoming HTTP request.
        vector_store_id: Public source name, ``dynamic-<name>``.
        auth: Authentication tuple from the auth dependency.

    Returns:
        One entry per attached document id.

    Raises:
        HTTPException: 404 when the store is not registered.

    """
    _ = auth
    _ = request
    check_configuration_loaded(configuration)
    source = _dynamic_source(vector_store_id)
    data = [
        _file_response(vector_store_id, file_id)
        for file_id in await _document_ids(source)
    ]
    return VectorStoreFilesListResponse(data=data)


@router.get(
    "/vector-stores/{vector_store_id}/files/{file_id}",
    responses=vector_store_file_responses,
)
@authorize(Action.READ_VECTOR_STORES)
async def get_vector_store_file(
    request: Request,
    vector_store_id: str,
    file_id: str,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
) -> VectorStoreFileResponse:
    """Return one file attached to a runtime vector store.

    Parameters:
        request: The incoming HTTP request.
        vector_store_id: Public source name, ``dynamic-<name>``.
        file_id: Document id recorded on the store.
        auth: Authentication tuple from the auth dependency.

    Returns:
        The attached file.

    Raises:
        HTTPException: 404 when the store or file is missing.

    """
    _ = auth
    _ = request
    check_configuration_loaded(configuration)
    source = _dynamic_source(vector_store_id)
    if file_id not in await _document_ids(source):
        _raise(NotFoundResponse(resource="file", resource_id=file_id))
    return _file_response(vector_store_id, file_id)


def _file_response(vector_store_id: str, file_id: str) -> VectorStoreFileResponse:
    """Build a completed vector-store file response."""
    return VectorStoreFileResponse(
        id=file_id,
        vector_store_id=vector_store_id,
        status="completed",
        attributes=None,
        last_error=None,
        object="vector_store.file",
    )


@router.delete(
    "/vector-stores/{vector_store_id}/files/{file_id}",
    responses=vector_store_file_delete_responses,
)
@authorize(Action.MANAGE_VECTOR_STORES)
async def delete_vector_store_file(
    request: Request,
    vector_store_id: str,
    file_id: str,
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
) -> VectorStoreFileDeleteResponse:
    """Remove one document from a runtime vector store.

    Parameters:
        request: The incoming HTTP request.
        vector_store_id: Public source name, ``dynamic-<name>``.
        file_id: Document id passed to attach.
        auth: Authentication tuple from the auth dependency.

    Returns:
        ``deleted`` is false when the store or file is missing.

    """
    _ = auth
    _ = request
    check_configuration_loaded(configuration)
    registry = KnowledgeSourceRegistry()
    source = registry.find_source(vector_store_id)
    if source is None or not vector_store_id.startswith(DYNAMIC_SOURCE_PREFIX):
        return VectorStoreFileDeleteResponse(deleted=False, file_id=file_id)
    removed = await source.remove_document(file_id)
    return VectorStoreFileDeleteResponse(deleted=removed, file_id=file_id)
