"""Unit tests for step persistence settings built from a query."""

import pytest

from agent.types.settings.step_persistence import StepPersistenceSettings
from models.api.requests import AGUIForwardedProps, QueryRequest


def test_query_does_not_select_step_persistence() -> None:
    """Every query keeps step persistence enabled.

    The history service decides whether a store exists. The query is accepted
    so every setting is built the same way.
    """
    request = QueryRequest(query="What is Kubernetes?")

    assert StepPersistenceSettings.from_query_request(
        request
    ) == StepPersistenceSettings(enabled=True)


@pytest.mark.parametrize(("mode", "enabled"), [("server", True), ("client", False)])
def test_agui_mode_selects_step_persistence(mode: str, enabled: bool) -> None:
    """Only server mode persists steps; in client mode the client owns history."""
    props = AGUIForwardedProps.model_validate({"mode": mode})

    assert StepPersistenceSettings.from_agui_request(props) == StepPersistenceSettings(
        enabled=enabled
    )


def test_agui_default_mode_does_not_persist_steps() -> None:
    """Omitted mode defaults to client, so steps are not persisted."""
    assert StepPersistenceSettings.from_agui_request(
        AGUIForwardedProps()
    ) == StepPersistenceSettings(enabled=False)
