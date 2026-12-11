"""Unit tests for step persistence settings built from a query or Responses request."""

import pytest

from agent.types.settings.step_persistence import StepPersistenceSettings
from models.api.requests import AGUIForwardedProps, QueryRequest
from models.api.requests.responses import ResponsesRequest


def test_query_does_not_select_step_persistence() -> None:
    """Every query keeps step persistence enabled.

    The history service decides whether a store exists. The query is accepted
    so every setting is built the same way.
    """
    request = QueryRequest(query="What is Kubernetes?")

    assert StepPersistenceSettings.from_query_request(
        request
    ) == StepPersistenceSettings(enabled=True)


def test_responses_store_flag_enables_step_persistence() -> None:
    """A Responses request with store enabled keeps step persistence on."""
    request = ResponsesRequest(input="What is Kubernetes?", store=True)

    assert StepPersistenceSettings.from_responses_request(
        request
    ) == StepPersistenceSettings(enabled=True)


def test_responses_store_flag_disables_step_persistence() -> None:
    """A Responses request with store disabled turns step persistence off."""
    request = ResponsesRequest(input="What is Kubernetes?", store=False)

    assert StepPersistenceSettings.from_responses_request(
        request
    ) == StepPersistenceSettings(enabled=False)


def test_omitted_responses_store_flag_enables_step_persistence() -> None:
    """An omitted store flag defaults to enabled step persistence."""
    request = ResponsesRequest(input="What is Kubernetes?")

    assert request.store is True
    assert StepPersistenceSettings.from_responses_request(
        request
    ) == StepPersistenceSettings(enabled=True)


@pytest.mark.parametrize(("mode", "enabled"), [("server", True), ("client", False)])
def test_agui_mode_selects_step_persistence(mode: str, enabled: bool) -> None:
    """Only server mode persists steps; in client mode the client owns history."""
    props = AGUIForwardedProps.model_construct(mode=mode)

    assert StepPersistenceSettings.from_agui_request(props) == StepPersistenceSettings(
        enabled=enabled
    )


def test_agui_default_mode_does_not_persist_steps() -> None:
    """Omitted mode defaults to client, so steps are not persisted."""
    assert StepPersistenceSettings.from_agui_request(
        AGUIForwardedProps.model_construct()
    ) == StepPersistenceSettings(enabled=False)
