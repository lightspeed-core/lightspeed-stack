"""Unit tests for MCP capability construction and session probes."""

# pylint: disable=protected-access

from types import SimpleNamespace
from typing import cast

import httpx
import pytest
from fastmcp.exceptions import AuthorizationError
from mcp.client.auth.exceptions import OAuthFlowError
from pydantic_ai.capabilities import MCP, PrefixTools
from pytest_mock import MockerFixture

from agent.capabilities.mcp.factory import (
    MCPFactory,
    _classify_mcp_failure,
    _flatten_exceptions,
    _process_headers,
    _reject_duplicate_capability_ids,
    _validate_mcp_capability,
)
from agent.types.errors.mcp import (
    MCPAuthError,
    MCPConnectionError,
    MCPDuplicateError,
    MCPHealthError,
)
from agent.types.settings import MCPSettings


class _ProbeToolset:
    """Async context manager standing in for an MCP toolset."""

    def __init__(
        self,
        *,
        error: BaseException | None = None,
        server_info: object = "docs",
        missing_info: bool = False,
    ) -> None:
        """Store the probe result the validation code will observe."""
        self._error = error
        self._server_info = server_info
        self._missing_info = missing_info

    async def __aenter__(self) -> "_ProbeToolset":
        """Enter the fake session, or raise the configured probe error."""
        if self._error is not None:
            raise self._error
        return self

    async def __aexit__(
        self,
        _exc_type: object,
        _exc: object,
        _traceback: object,
    ) -> None:
        """Leave the fake session."""

    @property
    def server_info(self) -> object:
        """Return the configured server info, or fail as an uninitialized session."""
        if self._missing_info:
            raise AttributeError("server_info")
        return self._server_info


def _capability(local: object, *, capability_id: str = "mcp.example-sse") -> MCP:
    """Build a capability-shaped object for the probe."""
    return cast(
        MCP,
        SimpleNamespace(
            id=capability_id,
            url="https://mcp.example/sse",
            local=local,
        ),
    )


def _http_error(
    status_code: int, www_authenticate: str | None = None
) -> httpx.HTTPStatusError:
    """Build an HTTP status error from a failed MCP request."""
    request = httpx.Request("GET", "https://mcp.example/sse")
    headers = {} if www_authenticate is None else {"WWW-Authenticate": www_authenticate}
    response = httpx.Response(status_code, headers=headers, request=request)
    return httpx.HTTPStatusError(
        f"HTTP {status_code}", request=request, response=response
    )


def _install_capability_builder(mocker: MockerFixture) -> list[dict[str, object]]:
    """Record the arguments used to construct each MCP capability."""
    mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)
    captured: list[dict[str, object]] = []

    def fake_mcp(**kwargs: object) -> SimpleNamespace:
        captured.append(kwargs)
        capability = SimpleNamespace(
            id=kwargs["id"],
            url=kwargs["url"],
            local=_ProbeToolset(server_info="docs"),
            defer_loading=False,
        )
        capability.prefix_tools = lambda prefix: PrefixTools(
            wrapped=cast(MCP, capability), prefix=prefix
        )
        return capability

    mocker.patch("agent.capabilities.mcp.factory.MCP", side_effect=fake_mcp)
    return captured


class TestProcessHeaders:
    """Separation of the Authorization header from the remaining MCP headers."""

    def test_missing_headers_stay_empty(self) -> None:
        """No headers produce no token and no remaining header map."""
        assert _process_headers(None) == (None, None)
        assert _process_headers({}) == (None, None)

    def test_authorization_header_is_case_insensitive(self) -> None:
        """The authorization token is removed from the remaining headers."""
        token, remaining = _process_headers(
            {
                "Authorization": "first",
                "X-Trace": "trace",
                "authorization": "second",
            }
        )

        assert token == "Bearer second"
        assert remaining == {"X-Trace": "trace"}

    def test_raw_authorization_token_gets_bearer_prefix(self) -> None:
        """File-based secrets are sent as Bearer tokens to the MCP server."""
        token, remaining = _process_headers({"Authorization": "test-secret-token"})

        assert token == "Bearer test-secret-token"
        assert remaining is None

    def test_existing_bearer_prefix_is_not_doubled(self) -> None:
        """A value that already has the Bearer scheme is left unchanged."""
        token, _ = _process_headers({"Authorization": "Bearer already"})

        assert token == "Bearer already"

    def test_headers_without_authorization_are_preserved(self) -> None:
        """A header map with no authorization entry is returned unchanged."""
        token, remaining = _process_headers({"X-Trace": "trace"})

        assert token is None
        assert remaining == {"X-Trace": "trace"}


class TestFlattenExceptions:
    """Nested exception groups raised while opening an MCP session."""

    def test_plain_exception_is_unchanged(self) -> None:
        """An exception that is not a group is the only cause."""
        error = ValueError("plain")

        assert _flatten_exceptions(error) == [error]

    def test_nested_groups_expand_depth_first(self) -> None:
        """Groups are replaced by their children, with nested groups expanded first."""
        first = ValueError("first")
        second = TypeError("second")
        third = OSError("third")
        nested = ExceptionGroup("nested", [first, second])
        outer = ExceptionGroup("outer", [nested, third])

        assert _flatten_exceptions(outer) == [first, second, third]


class TestValidateMcpCapability:
    """Classification of a failed or successful MCP session probe."""

    @pytest.mark.asyncio
    async def test_requires_a_local_toolset(self, mocker: MockerFixture) -> None:
        """A capability without a local toolset cannot be probed."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)

        with pytest.raises(ValueError, match="no local toolset"):
            await _validate_mcp_capability(_capability(object()))

    @pytest.mark.asyncio
    async def test_accepts_a_session_that_reports_server_info(
        self, mocker: MockerFixture, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A session that reports server info passes the probe."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)

        with caplog.at_level(
            "DEBUG", logger="lightspeed_stack.agent.capabilities.mcp.factory"
        ):
            await _validate_mcp_capability(
                _capability(_ProbeToolset(server_info="docs"))
            )

        assert "reported" in caplog.text

    @pytest.mark.asyncio
    async def test_missing_server_info_is_a_health_error(
        self, mocker: MockerFixture
    ) -> None:
        """A session that opened without server info fails the health check."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)

        with pytest.raises(MCPHealthError) as raised:
            await _validate_mcp_capability(
                _capability(_ProbeToolset(missing_info=True))
            )

        assert raised.value.message == "Server info not available"
        assert raised.value.capability_id == "mcp.example-sse"
        assert raised.value.url == "https://mcp.example/sse"
        assert raised.value.__cause__ is None

    @pytest.mark.asyncio
    async def test_mcp_error_is_reraised(self, mocker: MockerFixture) -> None:
        """An MCP error raised by the probe is not wrapped again."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)
        health = MCPHealthError("mcp.example-sse", "https://mcp.example/sse", "bad")

        with pytest.raises(MCPHealthError) as raised:
            await _validate_mcp_capability(_capability(_ProbeToolset(error=health)))

        assert raised.value is health

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "cause",
        [httpx.ConnectError("refused"), OSError("broken pipe")],
    )
    async def test_transport_failures_are_connection_errors(
        self, mocker: MockerFixture, cause: BaseException
    ) -> None:
        """Network and OS failures become connection errors."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)

        with pytest.raises(MCPConnectionError) as raised:
            await _validate_mcp_capability(_capability(_ProbeToolset(error=cause)))

        assert raised.value.message == str(cause)
        assert raised.value.__cause__ is cause
        assert not isinstance(raised.value, MCPAuthError)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "cause",
        [AuthorizationError("denied"), OAuthFlowError("oauth failed")],
    )
    async def test_credential_failures_are_auth_errors(
        self, mocker: MockerFixture, cause: BaseException
    ) -> None:
        """Authorization and OAuth failures become auth errors without a challenge."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)

        with pytest.raises(MCPAuthError) as raised:
            await _validate_mcp_capability(_capability(_ProbeToolset(error=cause)))

        assert raised.value.message == str(cause)
        assert raised.value.www_authenticate is None
        assert raised.value.__cause__ is cause

    @pytest.mark.asyncio
    async def test_http_401_includes_the_authenticate_challenge(
        self, mocker: MockerFixture
    ) -> None:
        """An HTTP 401 keeps the WWW-Authenticate challenge on the auth error."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)
        challenge = 'Bearer realm="mcp"'
        cause = _http_error(401, challenge)

        with pytest.raises(MCPAuthError) as raised:
            await _validate_mcp_capability(_capability(_ProbeToolset(error=cause)))

        assert raised.value.message == f"HTTP 401: {challenge}"
        assert raised.value.www_authenticate == challenge
        assert raised.value.__cause__ is cause

    @pytest.mark.asyncio
    async def test_http_403_is_an_auth_error(self, mocker: MockerFixture) -> None:
        """An HTTP 403 is an authentication failure even without a challenge."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)
        cause = _http_error(403)

        with pytest.raises(MCPAuthError) as raised:
            await _validate_mcp_capability(_capability(_ProbeToolset(error=cause)))

        assert raised.value.message == "HTTP 403"
        assert raised.value.www_authenticate is None

    @pytest.mark.asyncio
    async def test_http_500_is_a_health_error(self, mocker: MockerFixture) -> None:
        """An HTTP status other than 401 or 403 is a health failure."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)
        cause = _http_error(500)

        with pytest.raises(MCPHealthError) as raised:
            await _validate_mcp_capability(_capability(_ProbeToolset(error=cause)))

        assert type(raised.value) is MCPHealthError
        assert raised.value.message == "HTTP 500"
        assert raised.value.__cause__ is cause

    @pytest.mark.asyncio
    async def test_unclassified_error_is_a_health_error(
        self, mocker: MockerFixture
    ) -> None:
        """A probe failure that is not auth or connectivity is a health error."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)
        cause = RuntimeError("unexpected")

        with pytest.raises(MCPHealthError) as raised:
            await _validate_mcp_capability(_capability(_ProbeToolset(error=cause)))

        assert type(raised.value) is MCPHealthError
        assert raised.value.message == "unexpected"
        assert raised.value.__cause__ is cause

    @pytest.mark.asyncio
    async def test_auth_failure_wins_over_an_earlier_connection_error(
        self, mocker: MockerFixture
    ) -> None:
        """An authentication failure in a group wins over a connection error."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)
        auth = AuthorizationError("denied")
        group = ExceptionGroup("probe", [httpx.ConnectError("refused"), auth])

        with pytest.raises(MCPAuthError) as raised:
            await _validate_mcp_capability(_capability(_ProbeToolset(error=group)))

        assert raised.value.message == str(auth)
        assert raised.value.__cause__ is group

    @pytest.mark.asyncio
    async def test_nested_group_still_prefers_auth(self, mocker: MockerFixture) -> None:
        """Authentication nested inside a group still wins over a sibling connection error."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)
        auth = OAuthFlowError("oauth failed")
        group = ExceptionGroup(
            "outer",
            [httpx.ConnectError("refused"), ExceptionGroup("inner", [auth])],
        )

        with pytest.raises(MCPAuthError) as raised:
            await _validate_mcp_capability(_capability(_ProbeToolset(error=group)))

        assert raised.value.message == str(auth)
        assert raised.value.__cause__ is group

    @pytest.mark.asyncio
    async def test_group_of_connection_errors_is_a_connection_error(
        self, mocker: MockerFixture
    ) -> None:
        """The first connection error in a group classifies the probe."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)
        first = httpx.ConnectError("refused")
        group = ExceptionGroup("probe", [first, OSError("reset")])

        with pytest.raises(MCPConnectionError) as raised:
            await _validate_mcp_capability(_capability(_ProbeToolset(error=group)))

        assert raised.value.message == str(first)
        assert raised.value.__cause__ is group

    def test_empty_cause_list_uses_the_fallback(self) -> None:
        """When a failure has no flattened cause, the original exception is used."""
        fallback = RuntimeError("fallback")

        error_type, cause = _classify_mcp_failure([], fallback)

        assert error_type is MCPHealthError
        assert cause is fallback


class TestMCPFactory:
    """Building MCP capabilities from per-request settings."""

    @pytest.mark.asyncio
    async def test_disabled_server_is_skipped(self, mocker: MockerFixture) -> None:
        """A disabled setting does not construct a capability."""
        captured = _install_capability_builder(mocker)

        assert (
            await MCPFactory.build_capability(
                MCPSettings(id="docs", url="https://mcp.example/docs", enabled=False)
            )
            is None
        )
        assert captured == []

    @pytest.mark.asyncio
    async def test_empty_tool_allowlist_skips_the_server(
        self, mocker: MockerFixture
    ) -> None:
        """An empty tool list is treated as disabled."""
        captured = _install_capability_builder(mocker)

        assert (
            await MCPFactory.build_capability(
                MCPSettings(id="docs", url="https://mcp.example/docs", enabled=[])
            )
            is None
        )
        assert captured == []

    @pytest.mark.asyncio
    async def test_setting_url_is_used(self, mocker: MockerFixture) -> None:
        """The capability is built from the URL on the setting."""
        captured = _install_capability_builder(mocker)

        capability = await MCPFactory.build_capability(
            MCPSettings(id="docs", url="https://mcp.example/docs")
        )

        assert capability is not None
        assert captured == [
            {
                "id": "docs",
                "url": "https://mcp.example/docs",
                "authorization_token": None,
                "headers": None,
                "allowed_tools": None,
            }
        ]

    @pytest.mark.asyncio
    async def test_builds_a_probed_capability(self, mocker: MockerFixture) -> None:
        """An enabled server is built from its URL and probed before it is returned."""
        captured = _install_capability_builder(mocker)
        setting = MCPSettings(
            id="docs",
            url="https://mcp.example/sse",
            enabled=["search", "read"],
            headers={"Authorization": "Bearer secret", "X-Trace": "trace"},
        )

        capability = await MCPFactory.build_capability(setting)

        assert capability is not None
        assert capability.id == "docs"
        assert captured == [
            {
                "id": "docs",
                "url": "https://mcp.example/sse",
                "authorization_token": "Bearer secret",
                "headers": {"X-Trace": "trace"},
                "allowed_tools": ["search", "read"],
            }
        ]

    @pytest.mark.asyncio
    async def test_prefixes_local_tools_with_server_label(
        self, mocker: MockerFixture
    ) -> None:
        """Local MCP tools are registered as mcp__{label}__{bare}."""
        captured = _install_capability_builder(mocker)

        capability = await MCPFactory.build_capability(
            MCPSettings(id="jira", url="https://mcp.example/jira")
        )

        assert isinstance(capability, PrefixTools)
        assert capability.prefix == "mcp__jira_"
        assert capability.id == "jira"
        assert captured == [
            {
                "id": "jira",
                "url": "https://mcp.example/jira",
                "authorization_token": None,
                "headers": None,
                "allowed_tools": None,
            }
        ]

    @pytest.mark.asyncio
    async def test_probe_failure_propagates(self, mocker: MockerFixture) -> None:
        """A failed health check is raised to the caller."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)
        cause = httpx.ConnectError("refused")

        def fake_mcp(**kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(
                id=kwargs["id"],
                url=kwargs["url"],
                local=_ProbeToolset(error=cause),
            )

        mocker.patch("agent.capabilities.mcp.factory.MCP", side_effect=fake_mcp)

        with pytest.raises(MCPConnectionError) as raised:
            await MCPFactory.build_capability(
                MCPSettings(id="docs", url="https://mcp.example/docs")
            )

        assert raised.value.capability_id == "docs"
        assert raised.value.__cause__ is cause

    @pytest.mark.asyncio
    async def test_build_capabilities_skips_disabled_servers(
        self, mocker: MockerFixture
    ) -> None:
        """Only enabled servers are returned, in settings order."""
        captured = _install_capability_builder(mocker)

        capabilities = await MCPFactory.build_capabilities(
            [
                MCPSettings(id="one", url="https://mcp.example/one"),
                MCPSettings(id="two", url="https://mcp.example/two", enabled=False),
                MCPSettings(
                    id="two",
                    url="https://mcp.example/two",
                    headers={"X-Trace": "two"},
                ),
            ]
        )

        assert [capability.id for capability in capabilities] == ["one", "two"]
        assert [item["id"] for item in captured] == ["one", "two"]
        assert [item["url"] for item in captured] == [
            "https://mcp.example/one",
            "https://mcp.example/two",
        ]
        assert captured[0]["authorization_token"] is None
        assert captured[0]["headers"] is None
        assert captured[0]["allowed_tools"] is None
        assert captured[1]["headers"] == {"X-Trace": "two"}

    @pytest.mark.asyncio
    async def test_build_capabilities_without_settings_returns_empty(
        self, mocker: MockerFixture
    ) -> None:
        """Missing or empty settings produce no capabilities."""
        captured = _install_capability_builder(mocker)

        assert await MCPFactory.build_capabilities(None) == []
        assert await MCPFactory.build_capabilities([]) == []
        assert captured == []

    @pytest.mark.asyncio
    async def test_build_capabilities_stops_on_the_first_probe_failure(
        self, mocker: MockerFixture
    ) -> None:
        """A failed probe aborts the remaining servers."""
        mocker.patch("agent.capabilities.mcp.factory.MCPToolset", _ProbeToolset)
        calls: list[str] = []

        def fake_mcp(**kwargs: object) -> SimpleNamespace:
            url = str(kwargs["url"])
            calls.append(url)
            error = httpx.ConnectError("refused") if url.endswith("/one") else None
            return SimpleNamespace(
                id=kwargs["id"],
                url=url,
                local=_ProbeToolset(error=error),
            )

        mocker.patch("agent.capabilities.mcp.factory.MCP", side_effect=fake_mcp)

        with pytest.raises(MCPConnectionError) as raised:
            await MCPFactory.build_capabilities(
                [
                    MCPSettings(id="one", url="https://mcp.example/one"),
                    MCPSettings(id="two", url="https://mcp.example/two"),
                ]
            )

        assert raised.value.capability_id == "one"
        assert calls == ["https://mcp.example/one"]

    @pytest.mark.asyncio
    async def test_build_capabilities_rejects_duplicate_ids(
        self, mocker: MockerFixture
    ) -> None:
        """Two enabled servers with the same id are rejected before probing."""
        captured = _install_capability_builder(mocker)

        with pytest.raises(MCPDuplicateError) as raised:
            await MCPFactory.build_capabilities(
                [
                    MCPSettings(id="docs", url="https://mcp.example/one"),
                    MCPSettings(id="other", url="https://mcp.example/other"),
                    MCPSettings(id="docs", url="https://mcp.example/two"),
                ]
            )

        assert raised.value.capability_id == "docs"
        assert raised.value.url == "https://mcp.example/two"
        assert raised.value.message == "Duplicate MCP server id 'docs'"
        assert captured == []

    def test_disabled_servers_do_not_count_as_duplicate_ids(self) -> None:
        """A disabled server can reuse an id that an enabled server uses."""
        _reject_duplicate_capability_ids(
            [
                MCPSettings(id="docs", url="https://mcp.example/one", enabled=False),
                MCPSettings(id="docs", url="https://mcp.example/two"),
                MCPSettings(id="other", url="https://mcp.example/other", enabled=[]),
                MCPSettings(id="other", url="https://mcp.example/other"),
            ]
        )
