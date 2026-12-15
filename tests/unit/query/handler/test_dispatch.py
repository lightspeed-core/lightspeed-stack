"""Tests for the query handler public entry point."""

import pytest
from pytest_mock import MockerFixture

from query.handler.dispatch import handle_query
from tests.unit.query.handler.helpers import (
    MOCK_AUTH,
    http_request,
    make_prepared,
    query_request,
)
from utils.mcp.mcp_headers import McpHeaders


@pytest.mark.asyncio
async def test_handle_query_routes_buffered_runs(mocker: MockerFixture) -> None:
    """Prepared runs go to non_streaming_response when stream is false."""
    prepared = make_prepared()
    prepare = mocker.patch(
        "query.handler.dispatch.prepare_run",
        new=mocker.AsyncMock(return_value=prepared),
    )
    execute = mocker.patch(
        "query.handler.dispatch.non_streaming_response",
        new=mocker.AsyncMock(return_value="result"),
    )
    unused = mocker.patch(
        "query.handler.streaming.stream_response", new=mocker.AsyncMock()
    )

    request = http_request()
    body = query_request("hi")
    root_span = mocker.Mock()
    mcp_headers: McpHeaders = {}

    result = await handle_query(
        request,
        body,
        MOCK_AUTH,
        mcp_headers,
        root_span,
        stream=False,
    )

    assert result == "result"
    prepare.assert_awaited_once()
    assert prepare.await_args is not None
    assert prepare.await_args.args[0] is request
    execute.assert_awaited_once_with(prepared)
    unused.assert_not_called()
