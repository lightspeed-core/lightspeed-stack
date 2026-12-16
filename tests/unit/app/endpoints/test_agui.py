"""Unit tests for the AG-UI endpoint's root OpenTelemetry span."""

from typing import Any, Final

import pytest
from fastapi import HTTPException, Request, status
from fastapi.responses import StreamingResponse
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import StatusCode
from pytest_mock import MockerFixture

from app.endpoints.agui import agui_endpoint_handler
from authentication.interface import AuthTuple
from models.api.requests.agui import AGUIRunAgentInput
from tests.unit.utils.auth_helpers import mock_authorization_resolvers

MODULE: Final[str] = "app.endpoints.agui"
AUTH: Final[AuthTuple] = ("mock_user_id", "mock_username", False, "mock_token")
THREAD_ID: Final[str] = "thread-1"


def _run_input() -> AGUIRunAgentInput:
    """Build a minimal AG-UI run input with one user message."""
    return AGUIRunAgentInput.model_validate(
        {
            "threadId": THREAD_ID,
            "runId": "run-1",
            "state": None,
            "messages": [{"id": "m1", "role": "user", "content": "How do I scale?"}],
            "tools": [],
            "context": [],
        }
    )


def _patch_checks(mocker: MockerFixture, tracer: Any) -> None:
    """Patch the tracer, authorization, and pre-stream checks to pass."""
    mocker.patch(f"{MODULE}.tracer", tracer)
    mock_authorization_resolvers(mocker)
    mocker.patch(f"{MODULE}.check_configuration_loaded")
    mocker.patch(f"{MODULE}.check_mcp_auth", new=mocker.AsyncMock())
    mocker.patch(f"{MODULE}.check_tokens_available")
    mocker.patch(f"{MODULE}.validate_model_provider_override")
    mocker.patch(f"{MODULE}._validate_shield_ids_override")


@pytest.mark.asyncio
async def test_root_span_ends_with_attributes_when_validation_fails(
    mocker: MockerFixture, otel: tuple[Any, InMemorySpanExporter]
) -> None:
    """A pre-stream failure ends the root span, which keeps its attributes."""
    tracer, exporter = otel
    _patch_checks(mocker, tracer)
    mocker.patch(
        f"{MODULE}.check_tokens_available",
        side_effect=HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS),
    )

    with pytest.raises(HTTPException):
        await agui_endpoint_handler(
            request=Request(scope={"type": "http", "headers": []}),
            run_input=_run_input(),
            auth=AUTH,
            mcp_headers={},
        )

    spans = exporter.get_finished_spans()
    assert [span.name for span in spans] == ["agui.handle_request"]
    attrs = dict(spans[0].attributes or {})
    assert str(attrs["user.id"]).startswith("[hash:")
    assert attrs["request.input"] == "How do I scale?"
    assert attrs["session.id"] == THREAD_ID
    # use_span records the escaping exception; validation never completed.
    assert [event.name for event in spans[0].events] == ["exception"]
    assert spans[0].status.status_code == StatusCode.ERROR


@pytest.mark.asyncio
async def test_root_span_handed_to_stream_on_success(
    mocker: MockerFixture, otel: tuple[Any, InMemorySpanExporter]
) -> None:
    """On success the root span stays open and is passed to the run stream."""
    tracer, exporter = otel
    _patch_checks(mocker, tracer)
    agent_settings = mocker.Mock(provider="openai", model="gpt-5.2")
    mocker.patch(
        f"{MODULE}.AgentSettings.from_agui_request", return_value=agent_settings
    )
    mocker.patch(f"{MODULE}.AgentFactory.create_agent", new=mocker.AsyncMock())
    mocker.patch(f"{MODULE}.HistoryAwareAGUIAdapter")
    mocker.patch(
        f"{MODULE}.resolve_server_mode_run", new=mocker.AsyncMock(return_value=None)
    )
    run_agui_stream = mocker.patch(f"{MODULE}.run_agui_stream")

    response = await agui_endpoint_handler(
        request=Request(scope={"type": "http", "headers": []}),
        run_input=_run_input(),
        auth=AUTH,
        mcp_headers={},
    )

    assert isinstance(response, StreamingResponse)
    assert not exporter.get_finished_spans()
    root_span = run_agui_stream.call_args.kwargs["root_span"]
    assert root_span.name == "agui.handle_request"
    assert root_span.is_recording()
    assert [event.name for event in root_span.events] == ["validation.completed"]
    root_span.end()
    assert [span.name for span in exporter.get_finished_spans()] == [
        "agui.handle_request"
    ]
