"""Unit tests for routers.py."""

from collections.abc import Callable, Sequence
from enum import Enum
from typing import Any, Optional

from fastapi import FastAPI, routing
from fastapi.params import Depends
from starlette.routing import BaseRoute
from typing_extensions import TypeForm

from app.endpoints import (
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
    query_loop,
    rags_v1,
    responses_loop,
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
from app.routers import include_routers


class MockFastAPI(FastAPI):
    """Mock class for FastAPI."""

    def __init__(self) -> None:  # pylint: disable=super-init-not-called
        """Initialize mock class.

        Create a mock FastAPI-like app and initialize its router
        registry.

        The instance attribute `routers` is initialized as an empty
        list that will store tuples of (router, prefix), where
        `prefix` is the route prefix string or `None`.
        """
        self.routers: list[tuple[Any, Optional[str]]] = []

    def include_router(  # pylint: disable=too-many-arguments,arguments-differ
        self,
        router: Any,
        *,
        prefix: str = "",
        tags: Optional[list[str | Enum]] = None,
        dependencies: Optional[Sequence[Depends | TypeForm[Any]]] = None,
        responses: Optional[  # pylint: disable=redefined-outer-name
            dict[int | str, dict[str, Any]]
        ] = None,
        deprecated: Optional[bool] = None,
        include_in_schema: Optional[bool] = None,
        default_response_class: Optional[Any] = None,
        callbacks: Optional[list[BaseRoute]] = None,
        generate_unique_id_function: Optional[Callable[[routing.APIRoute], str]] = None,
        max_body_size: Optional[int] = None,
        form_limits: Optional[Any] = None,
    ) -> None:
        """Register new router.

        Register a router and its mount prefix on the mock FastAPI
        app for test inspection.

        Parameters:
        ----------
            router (Any): Router object to register.
            prefix (str): Mount prefix to associate with the router.

        Notes:
        -----
            Accepts additional FastAPI-compatible parameters for
            API compatibility but ignores them; only the (router,
            prefix) pair is recorded.

        """
        self.routers.append((router, prefix))

    def get_routers(self) -> list[Any]:
        """Retrieve all routers defined in mocked REST API.

        Returns:
            routers (list[Any]): List of registered router objects in the order they were added.

        """
        return [r[0] for r in self.routers]

    def get_router_prefix(self, router: Any) -> Optional[str]:
        """Retrieve router prefix configured for mocked REST API.

        Get the prefix associated with a registered router in the mock FastAPI.

        Parameters:
        ----------
            router (Any): Router object to look up.

        Returns:
        -------
            Optional[str]: The prefix string for the router, or `None` if the
            router was registered without a prefix.

        Raises:
        ------
            IndexError: If the router is not registered in the mock app.

        """
        return next(filter(lambda r: r[0] == router, self.routers))[1]


def test_include_routers() -> None:
    """Test the function include_routers."""
    app = MockFastAPI()
    include_routers(app)

    # are all routers added?
    assert len(app.routers) == 26
    assert root.router in app.get_routers()
    assert info.router in app.get_routers()
    assert models_registry.router in app.get_routers()
    assert tools.router in app.get_routers()
    assert mcp_auth.router in app.get_routers()
    assert mcp_servers.router in app.get_routers()
    assert shields.router in app.get_routers()
    assert skills.router in app.get_routers()
    assert local_prompts.router in app.get_routers()
    assert rags_v1.router in app.get_routers()
    assert saved_prompts.router in app.get_routers()
    assert query_loop.router in app.get_routers()
    assert streaming_query_loop.router in app.get_routers()
    assert config.router in app.get_routers()
    assert feedback.router in app.get_routers()
    assert health.router in app.get_routers()
    assert authorized.router in app.get_routers()
    # assert conversations.router in app.get_routers()
    assert conversations_v2.router in app.get_routers()
    assert conversations_v3.router in app.get_routers()
    assert metrics.router in app.get_routers()
    assert rlsapi_v1.router in app.get_routers()
    assert a2a.router in app.get_routers()
    assert stream_interrupt.router in app.get_routers()
    assert responses_loop.router in app.get_routers()
    assert vector_stores.router in app.get_routers()
    assert agui.router in app.get_routers()


def test_check_prefixes() -> None:
    """Test the router prefixes.

    Verify that include_routers registers the expected routers with their configured URL prefixes.

    Asserts that 26 routers are registered on a MockFastAPI instance and that
    each router's prefix matches the expected value (e.g., root, health,
    authorized, metrics use an empty prefix; most API routers use "/v1";
    conversations_v2 uses "/v2"; conversations_v3 uses "/v3").
    """
    app = MockFastAPI()
    include_routers(app)

    # are all routers added?
    assert len(app.routers) == 26
    assert app.get_router_prefix(root.router) == ""
    assert app.get_router_prefix(info.router) == "/v1"
    assert app.get_router_prefix(models_registry.router) == "/v1"
    assert app.get_router_prefix(tools.router) == "/v1"
    assert app.get_router_prefix(mcp_auth.router) == "/v1"
    assert app.get_router_prefix(mcp_servers.router) == "/v1"
    assert app.get_router_prefix(shields.router) == "/v1"
    assert app.get_router_prefix(skills.router) == "/v1"
    assert app.get_router_prefix(local_prompts.router) == "/v1"
    assert app.get_router_prefix(saved_prompts.router) == "/v1"
    assert app.get_router_prefix(rags_v1.router) == "/v1"
    assert app.get_router_prefix(query_loop.router) == "/v1"
    assert app.get_router_prefix(streaming_query_loop.router) == "/v1"
    assert app.get_router_prefix(config.router) == "/v1"
    assert app.get_router_prefix(feedback.router) == "/v1"
    assert app.get_router_prefix(health.router) == ""
    assert app.get_router_prefix(authorized.router) == ""
    # assert app.get_router_prefix(conversations.router) == "/v1"
    assert app.get_router_prefix(conversations_v2.router) == "/v2"
    assert app.get_router_prefix(conversations_v3.router) == "/v3"
    assert app.get_router_prefix(metrics.router) == ""
    assert app.get_router_prefix(rlsapi_v1.router) == "/v1"
    assert app.get_router_prefix(a2a.router) == ""
    assert app.get_router_prefix(stream_interrupt.router) == "/v1"
    assert app.get_router_prefix(responses_loop.router) == "/v1"
    assert app.get_router_prefix(vector_stores.router) == "/v1"
    assert app.get_router_prefix(agui.router) == "/v1"
