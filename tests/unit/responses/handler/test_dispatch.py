"""Tests for the Responses handler public entry point."""

import pytest
from pytest_mock import MockerFixture

from models.api.requests.responses import ResponsesRequest
from responses.handler.dispatch import handle_responses
from tests.unit.responses.handler.helpers import MOCK_AUTH, http_request, make_prepared
from utils.mcp.mcp_headers import McpHeaders


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stream", "execute_patch", "unused_patch"),
    [
        (False, "non_streaming_response", "stream_response"),
        (True, "stream_response", "non_streaming_response"),
    ],
)
async def test_handle_responses_routes_by_stream_flag(
    mocker: MockerFixture,
    stream: bool,
    execute_patch: str,
    unused_patch: str,
) -> None:
    """Prepared runs go to stream_response or non_streaming_response by request flag."""
    prepared = make_prepared(stream=stream)
    prepare = mocker.patch(
        "responses.handler.dispatch.prepare_run",
        new=mocker.AsyncMock(return_value=prepared),
    )
    execute = mocker.patch(
        f"responses.handler.dispatch.{execute_patch}",
        new=mocker.AsyncMock(return_value="result"),
    )
    unused = mocker.patch(
        f"responses.handler.dispatch.{unused_patch}", new=mocker.AsyncMock()
    )

    request = http_request()
    responses_request = ResponsesRequest(input="hi", stream=stream)
    background_tasks = mocker.Mock()
    root_span = mocker.Mock()
    mcp_headers: McpHeaders = {}

    result = await handle_responses(
        request,
        responses_request,
        MOCK_AUTH,
        mcp_headers,
        background_tasks,
        root_span,
    )

    assert result == "result"
    prepare.assert_awaited_once()
    assert prepare.await_args is not None
    assert prepare.await_args.args[0] is request
    execute.assert_awaited_once_with(prepared)
    unused.assert_not_called()
