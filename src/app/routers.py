"""REST API routers."""

from fastapi import FastAPI

from app.endpoints import (
    # A2A (Agent-to-Agent) protocol support
    a2a,
    agui,
    authorized,
    config,
    conversations_v2,
    conversations_v3,
    feedback,
    health,
    info,
    local_prompts,
    mcp_auth,
    mcp_servers,
    metrics,
    models_registry,
    # Query endpoints for Response API support
    query_loop,
    rags_v1,
    responses_loop,
    # RHEL Lightspeed rlsapi v1 compatibility
    rlsapi_v1,
    root,
    saved_prompts,
    shields,
    skills,
    stream_interrupt,
    streaming_query_loop,
    tools,
    vector_stores,
)


def include_routers(app: FastAPI) -> None:
    """Include FastAPI routers for different endpoints.

    Register and mount project routers on the given FastAPI application.

    Registers endpoint routers and assigns URL prefixes: most endpoints are
    mounted under "/v1", v2 routers under "/v2", v3 routers under "/v3", and
    core endpoints (health, authorized, metrics) are mounted without a version
    prefix.

    Parameters:
    ----------
        app (FastAPI): The FastAPI application to which routers will be attached.

    """
    app.include_router(root.router)

    app.include_router(info.router, prefix="/v1")
    app.include_router(models_registry.router, prefix="/v1")
    app.include_router(tools.router, prefix="/v1")
    app.include_router(mcp_auth.router, prefix="/v1")
    app.include_router(mcp_servers.router, prefix="/v1")
    app.include_router(shields.router, prefix="/v1")
    app.include_router(skills.router, prefix="/v1")
    app.include_router(rags_v1.router, prefix="/v1")
    app.include_router(local_prompts.router, prefix="/v1")
    app.include_router(vector_stores.router, prefix="/v1")
    # Query endpoints
    app.include_router(query_loop.router, prefix="/v1")
    app.include_router(streaming_query_loop.router, prefix="/v1")
    app.include_router(stream_interrupt.router, prefix="/v1")
    app.include_router(config.router, prefix="/v1")
    app.include_router(saved_prompts.router, prefix="/v1")
    app.include_router(feedback.router, prefix="/v1")
    app.include_router(conversations_v2.router, prefix="/v2")
    app.include_router(conversations_v3.router, prefix="/v3")
    app.include_router(responses_loop.router, prefix="/v1")
    # RHEL Lightspeed rlsapi v1 compatibility - stateless CLA (Command Line Assistant) endpoint
    app.include_router(rlsapi_v1.router, prefix="/v1")

    # road-core does not version these endpoints
    app.include_router(health.router)
    app.include_router(authorized.router)
    app.include_router(metrics.router)

    # A2A (Agent-to-Agent) protocol endpoint
    app.include_router(a2a.router)

    # AG-UI protocol endpoint
    app.include_router(agui.router, prefix="/v1")
