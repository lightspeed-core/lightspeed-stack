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
@pytest.mark.parametrize(
    ("stream", "execute_patch", "unused_patch"),
    [
        (False, "non_streaming_response", "stream_response"),
        (True, "stream_response", "non_streaming_response"),
    ],
)
async def test_handle_query_routes_by_stream_flag(
    mocker: MockerFixture,
    stream: bool,
    execute_patch: str,
    unused_patch: str,
) -> None:
    """Prepared runs go to stream_response or non_streaming_response by stream flag."""
    prepared = make_prepared()
    prepare = mocker.patch(
        "query.handler.dispatch.prepare_run",
        new=mocker.AsyncMock(return_value=prepared),
    )
    execute = mocker.patch(
        f"query.handler.dispatch.{execute_patch}",
        new=mocker.AsyncMock(return_value="result"),
    )
    unused = mocker.patch(
        f"query.handler.dispatch.{unused_patch}", new=mocker.AsyncMock()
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
        stream=stream,
    )

    assert result == "result"
    prepare.assert_awaited_once()
    assert prepare.await_args is not None
    assert prepare.await_args.args[0] is request
    execute.assert_awaited_once_with(prepared)
    unused.assert_not_called()
