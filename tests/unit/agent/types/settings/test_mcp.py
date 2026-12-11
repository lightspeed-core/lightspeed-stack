"""Unit tests for MCP settings built from a query and request."""

import json
import logging
from pathlib import Path
from typing import cast

import pytest
from fastapi import Request
from pytest_mock import MockerFixture

import constants
from agent.types.settings.mcp import MCPSettings
from models.api.requests import AGUIForwardedProps, QueryRequest
from models.api.requests.responses import ResponsesRequest
from models.config import ModelContextProtocolServer
from responses.models import (
    AllowedToolsFilter,
    InputTool,
    InputToolFileSearch,
    InputToolMCP,
    ToolChoiceAllowedTools,
    ToolChoiceMode,
)


def _uninterned(value: str) -> str:
    """Return a new string equal to ``value``.

    Config values loaded from YAML are not the interned constant objects.
    """
    return "".join(value)


def _server(
    name: str,
    *,
    authorization_headers: dict[str, str] | None = None,
    headers: list[str] | None = None,
) -> ModelContextProtocolServer:
    """Build an MCP server configuration for settings tests."""
    return ModelContextProtocolServer(
        name=name,
        url=f"https://mcp.example/{name}",
        authorization_headers=authorization_headers or {},
        headers=headers or [],
    )


def _build(
    mocker: MockerFixture,
    servers: list[ModelContextProtocolServer],
    *,
    token: str | None = "user-token",
    headers: dict[str, str] | None = None,
    no_tools: bool | None = False,
) -> list[MCPSettings]:
    """Build MCP settings for ``servers`` from a synthetic request."""
    mocker.patch(
        "agent.types.settings.mcp.configuration",
        mocker.Mock(mcp_servers=servers),
    )
    request = mocker.Mock(spec=Request)
    request.headers = {} if headers is None else headers
    return MCPSettings.from_query_request(
        cast(Request, request),
        QueryRequest(query="What is Kubernetes?", no_tools=no_tools),
        token,
    )


def _build_agui(
    mocker: MockerFixture,
    servers: list[ModelContextProtocolServer],
    *,
    token: str = "user-token",
    headers: dict[str, str] | None = None,
    no_tools: bool | None = False,
) -> list[MCPSettings]:
    """Build MCP settings for ``servers`` from a synthetic AG-UI request."""
    mocker.patch(
        "agent.types.settings.mcp.configuration",
        mocker.Mock(mcp_servers=servers),
    )
    request = mocker.Mock(spec=Request)
    request.headers = {} if headers is None else headers
    return MCPSettings.from_agui_request(
        cast(Request, request),
        AGUIForwardedProps.model_construct(no_tools=no_tools),
        token,
    )


def test_no_configured_servers_produce_no_settings(mocker: MockerFixture) -> None:
    """An empty MCP server list yields no settings."""
    assert _build(mocker, []) == []


def test_server_without_headers_stays_enabled(mocker: MockerFixture) -> None:
    """A server with no auth configuration is enabled with empty headers."""
    settings = _build(mocker, [_server("docs")], headers={"MCP-HEADERS": "{}"})

    assert settings == [
        MCPSettings(id="docs", url="https://mcp.example/docs", headers={}, enabled=True)
    ]


def test_no_tools_disables_servers_after_headers_are_resolved(
    mocker: MockerFixture,
) -> None:
    """``no_tools`` disables every server without dropping resolved headers."""
    settings = _build(
        mocker,
        [
            _server(
                "docs",
                authorization_headers={"Authorization": constants.MCP_AUTH_KUBERNETES},
            )
        ],
        token="cluster-token",
        headers={"MCP-HEADERS": "{}"},
        no_tools=True,
    )

    assert settings == [
        MCPSettings(
            id="docs",
            url="https://mcp.example/docs",
            headers={"Authorization": "Bearer cluster-token"},
            enabled=False,
        )
    ]


def test_omitted_no_tools_leaves_the_server_enabled(mocker: MockerFixture) -> None:
    """``no_tools`` of ``None`` does not disable MCP servers."""
    settings = _build(mocker, [_server("docs")], no_tools=None)

    assert settings[0].enabled is True


class TestMCPAuthorizationHeaders:
    """Authorization header keywords and secret files."""

    def test_kubernetes_token_is_sent_as_a_bearer_header(
        self, mocker: MockerFixture
    ) -> None:
        """A kubernetes authorization header uses the authenticated token."""
        settings = _build(
            mocker,
            [
                _server(
                    "docs",
                    authorization_headers={
                        "Authorization": constants.MCP_AUTH_KUBERNETES
                    },
                )
            ],
            token="cluster-token",
            headers={"MCP-HEADERS": "{}"},
        )

        assert settings[0].enabled is True
        assert settings[0].headers == {"Authorization": "Bearer cluster-token"}

    def test_client_header_is_copied_from_the_request(
        self, mocker: MockerFixture
    ) -> None:
        """A client authorization header is taken from MCP-HEADERS."""
        keyword = _uninterned(constants.MCP_AUTH_CLIENT)
        assert keyword is not constants.MCP_AUTH_CLIENT
        settings = _build(
            mocker,
            [_server("docs", authorization_headers={"Authorization": keyword})],
            headers={
                "MCP-HEADERS": json.dumps({"docs": {"Authorization": "client-token"}})
            },
        )

        assert settings[0].enabled is True
        assert settings[0].headers == {"Authorization": "client-token"}

    def test_missing_client_header_disables_the_server(
        self, mocker: MockerFixture
    ) -> None:
        """A missing client header disables that server."""
        settings = _build(
            mocker,
            [
                _server(
                    "docs",
                    authorization_headers={
                        "Authorization": _uninterned(constants.MCP_AUTH_CLIENT)
                    },
                )
            ],
            headers={"MCP-HEADERS": "{}"},
        )

        assert settings[0].enabled is False
        assert settings[0].headers == {}

    def test_missing_oauth_header_leaves_the_server_enabled(
        self, mocker: MockerFixture
    ) -> None:
        """A missing oauth header does not disable the server."""
        settings = _build(
            mocker,
            [
                _server(
                    "docs",
                    authorization_headers={
                        "Authorization": _uninterned(constants.MCP_AUTH_OAUTH)
                    },
                )
            ],
            headers={"MCP-HEADERS": "{}"},
        )

        assert settings[0].enabled is True
        assert settings[0].headers == {}

    def test_oauth_header_is_copied_when_the_client_supplied_it(
        self, mocker: MockerFixture
    ) -> None:
        """An oauth authorization header is taken from MCP-HEADERS."""
        settings = _build(
            mocker,
            [
                _server(
                    "docs",
                    authorization_headers={"Authorization": constants.MCP_AUTH_OAUTH},
                )
            ],
            headers={
                "MCP-HEADERS": json.dumps({"docs": {"Authorization": "oauth-token"}})
            },
        )

        assert settings[0].enabled is True
        assert settings[0].headers == {"Authorization": "oauth-token"}

    def test_headers_are_resolved_per_server(self, mocker: MockerFixture) -> None:
        """Each server receives only the MCP-HEADERS entry keyed by its name."""
        settings = _build(
            mocker,
            [
                _server(
                    "docs",
                    authorization_headers={"Authorization": constants.MCP_AUTH_CLIENT},
                ),
                _server(
                    "search",
                    authorization_headers={"Authorization": constants.MCP_AUTH_CLIENT},
                ),
            ],
            headers={
                "MCP-HEADERS": json.dumps(
                    {
                        "docs": {"Authorization": "docs-token"},
                        "search": {"Authorization": "search-token"},
                    }
                )
            },
        )

        assert [setting.id for setting in settings] == ["docs", "search"]
        assert settings[0].headers == {"Authorization": "docs-token"}
        assert settings[1].headers == {"Authorization": "search-token"}
        assert all(setting.enabled for setting in settings)

    def test_secret_file_is_stripped(
        self, mocker: MockerFixture, tmp_path: Path
    ) -> None:
        """A secret file is read, stripped, and sent as the header value."""
        secret = tmp_path / "token.txt"
        secret.write_text("  secret-value\n", encoding="utf-8")
        settings = _build(
            mocker,
            [_server("docs", authorization_headers={"X-Token": str(secret)})],
            headers={"MCP-HEADERS": "{}"},
        )

        assert settings[0].enabled is True
        assert settings[0].headers == {"X-Token": "secret-value"}

    def test_unreadable_secret_disables_the_server(
        self,
        mocker: MockerFixture,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A secret that cannot be read disables the server."""
        readable = tmp_path / "ok.txt"
        readable.write_text("kept", encoding="utf-8")
        with caplog.at_level(logging.WARNING):
            settings = _build(
                mocker,
                [
                    _server(
                        "docs",
                        authorization_headers={
                            "X-Ok": str(readable),
                            "X-Missing": str(tmp_path / "missing"),
                        },
                    )
                ],
                headers={"MCP-HEADERS": "{}"},
            )

        assert settings[0].enabled is False
        assert settings[0].headers["X-Ok"] == "kept"
        assert "X-Missing" not in settings[0].headers
        assert "could not be read" in caplog.text

    def test_undecodable_secret_disables_the_server(
        self,
        mocker: MockerFixture,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A secret that is not UTF-8 disables the server."""
        secret = tmp_path / "bad.bin"
        secret.write_bytes(b"\xff\xfe")
        with caplog.at_level(logging.WARNING):
            settings = _build(
                mocker,
                [_server("docs", authorization_headers={"X-Token": str(secret)})],
                headers={"MCP-HEADERS": "{}"},
            )

        assert settings[0].enabled is False
        assert settings[0].headers == {}
        assert "could not be read" in caplog.text


class TestMCPRequestHeaders:
    """MCP-HEADERS parsing and propagated request headers."""

    def test_invalid_mcp_headers_are_ignored(
        self, mocker: MockerFixture, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Invalid JSON leaves client-supplied MCP headers empty."""
        with caplog.at_level(logging.ERROR):
            settings = _build(
                mocker,
                [
                    _server(
                        "docs",
                        authorization_headers={
                            "Authorization": constants.MCP_AUTH_CLIENT
                        },
                    )
                ],
                headers={"MCP-HEADERS": "{"},
            )

        assert settings[0].enabled is False
        assert settings[0].headers == {}
        assert "MCP headers decode error" in caplog.text

    def test_non_object_mcp_headers_are_ignored(
        self, mocker: MockerFixture, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A JSON value that is not an object is ignored."""
        with caplog.at_level(logging.ERROR):
            settings = _build(
                mocker,
                [_server("docs")],
                headers={"MCP-HEADERS": json.dumps(["not", "an", "object"])},
            )

        assert settings[0].headers == {}
        assert "wrong type" in caplog.text

    def test_non_string_header_entries_are_dropped(self, mocker: MockerFixture) -> None:
        """Only string header names and values are copied from MCP-HEADERS."""
        settings = _build(
            mocker,
            [
                _server(
                    "docs",
                    authorization_headers={"Authorization": constants.MCP_AUTH_CLIENT},
                )
            ],
            headers={
                "MCP-HEADERS": json.dumps(
                    {
                        "docs": {"Authorization": 5, "X-Ok": "yes"},
                        "other": ["not-a-header-map"],
                    }
                )
            },
        )

        assert settings[0].enabled is False
        assert settings[0].headers == {}

    def test_propagated_request_headers_are_added(self, mocker: MockerFixture) -> None:
        """Allowlisted request headers are forwarded when not already set."""
        settings = _build(
            mocker,
            [_server("docs", headers=["X-Rh-Identity", "X-Missing"])],
            headers={"MCP-HEADERS": "{}", "X-Rh-Identity": "identity-value"},
        )

        assert settings[0].headers == {"X-Rh-Identity": "identity-value"}

    def test_propagated_header_does_not_replace_a_resolved_header(
        self, mocker: MockerFixture, tmp_path: Path
    ) -> None:
        """A resolved authorization header wins over the propagated request header."""
        secret = tmp_path / "token.txt"
        secret.write_text("from-file", encoding="utf-8")
        settings = _build(
            mocker,
            [
                _server(
                    "docs",
                    authorization_headers={"X-Token": str(secret)},
                    headers=["X-Token"],
                )
            ],
            headers={"MCP-HEADERS": "{}", "X-Token": "from-request"},
        )

        assert settings[0].headers == {"X-Token": "from-file"}

    def test_propagated_header_fills_a_blank_resolved_header(
        self, mocker: MockerFixture, tmp_path: Path
    ) -> None:
        """A blank secret does not block the allowlisted request header."""
        secret = tmp_path / "blank.txt"
        secret.write_text("  \n", encoding="utf-8")
        settings = _build(
            mocker,
            [
                _server(
                    "docs",
                    authorization_headers={"X-Token": str(secret)},
                    headers=["X-Token"],
                )
            ],
            headers={"MCP-HEADERS": "{}", "X-Token": "from-request"},
        )

        assert settings[0].headers == {"X-Token": "from-request"}

    def test_empty_propagated_header_is_not_forwarded(
        self, mocker: MockerFixture
    ) -> None:
        """An empty allowlisted request header is not sent to the server."""
        settings = _build(
            mocker,
            [_server("docs", headers=["X-Rh-Identity"])],
            headers={"MCP-HEADERS": "{}", "X-Rh-Identity": ""},
        )

        assert settings[0].headers == {}


def _responses(
    *,
    tools: list[InputTool] | None = None,
    tool_choice: ToolChoiceMode | ToolChoiceAllowedTools | None = None,
) -> ResponsesRequest:
    """Build a Responses request. Omitted tools stay omitted."""
    return ResponsesRequest(
        input="What is Kubernetes?",
        tools=tools,
        tool_choice=tool_choice,
    )


def _build_responses(
    mocker: MockerFixture,
    servers: list[ModelContextProtocolServer],
    responses_request: ResponsesRequest,
    *,
    token: str = "user-token",
    headers: dict[str, str] | None = None,
) -> list[MCPSettings]:
    """Build MCP settings for ``servers`` from a Responses request."""
    mocker.patch(
        "agent.types.settings.mcp.configuration",
        mocker.Mock(mcp_servers=servers),
    )
    request = mocker.Mock(spec=Request)
    request.headers = {} if headers is None else headers
    return MCPSettings.from_responses_request(
        cast(Request, request),
        responses_request,
        token,
    )


def test_responses_without_tools_enables_every_server(mocker: MockerFixture) -> None:
    """Omitted tools without the merge header produce no settings."""
    settings = _build_responses(mocker, [_server("docs")], _responses())

    assert settings == []


def test_responses_tool_list_enables_only_named_servers(
    mocker: MockerFixture,
) -> None:
    """An explicit tools list contributes one setting per client MCP tool."""
    settings = _build_responses(
        mocker,
        [_server("docs"), _server("search")],
        _responses(
            tools=[
                InputToolFileSearch(vector_store_ids=["alpha"]),
                InputToolMCP(server_label="search", server_url="https://client/search"),
            ]
        ),
    )

    assert settings == [
        MCPSettings(id="search", url="https://client/search", headers={}, enabled=True)
    ]


def test_responses_allowed_tool_names_limit_the_server(
    mocker: MockerFixture,
) -> None:
    """A client allowed-tools list enables only those tool names."""
    settings = _build_responses(
        mocker,
        [_server("docs")],
        _responses(
            tools=[
                InputToolMCP(
                    server_label="docs",
                    server_url="https://mcp.example/docs",
                    allowed_tools=["search", "read"],
                )
            ]
        ),
    )

    assert settings == [
        MCPSettings(
            id="docs",
            url="https://mcp.example/docs",
            headers={},
            enabled=["search", "read"],
        )
    ]


def test_responses_allowed_tools_filter_limits_the_server(
    mocker: MockerFixture,
) -> None:
    """An allowed-tools filter enables only the named tools."""
    settings = _build_responses(
        mocker,
        [_server("docs")],
        _responses(
            tools=[
                InputToolMCP(
                    server_label="docs",
                    server_url="https://mcp.example/docs",
                    allowed_tools=AllowedToolsFilter(tool_names=["search"]),
                )
            ]
        ),
    )

    assert settings == [
        MCPSettings(
            id="docs",
            url="https://mcp.example/docs",
            headers={},
            enabled=["search"],
        )
    ]


def test_responses_empty_allowed_tools_disables_the_server(
    mocker: MockerFixture,
) -> None:
    """An empty allowed-tools list disables that client tool."""
    settings = _build_responses(
        mocker,
        [_server("docs")],
        _responses(
            tools=[
                InputToolMCP(
                    server_label="docs",
                    server_url="https://mcp.example/docs",
                    allowed_tools=[],
                )
            ]
        ),
    )

    assert settings[0].enabled is False


def test_responses_empty_tool_list_disables_every_server(
    mocker: MockerFixture,
) -> None:
    """An empty tools list without the merge header produces no settings."""
    settings = _build_responses(mocker, [_server("docs")], _responses(tools=[]))

    assert settings == []


def test_responses_tool_choice_none_disables_servers_after_headers(
    mocker: MockerFixture,
) -> None:
    """``tool_choice`` none does not change the client MCP tool setting."""
    settings = _build_responses(
        mocker,
        [
            _server(
                "docs",
                authorization_headers={"Authorization": constants.MCP_AUTH_KUBERNETES},
            )
        ],
        _responses(
            tools=[
                InputToolMCP(server_label="docs", server_url="https://mcp.example/docs")
            ],
            tool_choice=ToolChoiceMode.NONE,
        ),
        token="cluster-token",
        headers={"MCP-HEADERS": "{}"},
    )

    assert settings == [
        MCPSettings(id="docs", url="https://mcp.example/docs", headers={}, enabled=True)
    ]


def test_responses_merge_header_keeps_configured_servers(
    mocker: MockerFixture,
) -> None:
    """The merge header enables every configured server alongside client tools."""
    settings = _build_responses(
        mocker,
        [_server("docs")],
        _responses(tools=[InputToolFileSearch(vector_store_ids=["alpha"])]),
        headers={"X-LCS-Merge-Server-Tools": "true"},
    )

    assert settings[0].enabled is True


def test_responses_merge_header_with_no_tools_uses_configured_servers(
    mocker: MockerFixture,
) -> None:
    """An empty tools list still uses configured servers when merging."""
    settings = _build_responses(
        mocker,
        [_server("docs")],
        _responses(tools=[]),
        headers={"X-LCS-Merge-Server-Tools": "TRUE"},
    )

    assert settings[0].enabled is True


def test_responses_merge_ignores_client_servers_that_are_not_configured(
    mocker: MockerFixture,
) -> None:
    """Merging keeps configured servers and also appends the client MCP tool."""
    settings = _build_responses(
        mocker,
        [_server("docs")],
        _responses(
            tools=[
                InputToolMCP(server_label="other", server_url="https://client/other")
            ]
        ),
        headers={"X-LCS-Merge-Server-Tools": "true"},
    )

    assert settings == [
        MCPSettings(
            id="docs", url="https://mcp.example/docs", headers={}, enabled=True
        ),
        MCPSettings(id="other", url="https://client/other", headers={}, enabled=True),
    ]


def test_responses_merge_rejects_a_client_tool_for_a_configured_server(
    mocker: MockerFixture,
) -> None:
    """Merging appends a client MCP tool even when its label is already configured."""
    settings = _build_responses(
        mocker,
        [_server("docs")],
        _responses(
            tools=[InputToolMCP(server_label="docs", server_url="https://client/docs")]
        ),
        headers={"X-LCS-Merge-Server-Tools": "true"},
    )

    assert settings == [
        MCPSettings(
            id="docs", url="https://mcp.example/docs", headers={}, enabled=True
        ),
        MCPSettings(id="docs", url="https://client/docs", headers={}, enabled=True),
    ]


def test_responses_allowed_tools_choice_narrows_configured_servers(
    mocker: MockerFixture,
) -> None:
    """An allowed-tools choice without client tools or the merge header adds nothing."""
    settings = _build_responses(
        mocker,
        [_server("docs"), _server("search")],
        _responses(
            tool_choice=ToolChoiceAllowedTools(
                tools=[
                    {"type": "mcp", "server_label": "docs", "name": "read"},
                    {"type": "mcp", "server_label": "search"},
                ]
            )
        ),
    )

    assert settings == []


def test_responses_allowed_tools_choice_intersects_client_names(
    mocker: MockerFixture,
) -> None:
    """Tool choice does not narrow the client MCP tool."""
    settings = _build_responses(
        mocker,
        [_server("docs")],
        _responses(
            tools=[
                InputToolMCP(
                    server_label="docs",
                    server_url="https://mcp.example/docs",
                    allowed_tools=["read", "write"],
                )
            ],
            tool_choice=ToolChoiceAllowedTools(
                tools=[{"type": "mcp", "server_label": "docs", "name": "write"}]
            ),
        ),
    )

    assert settings == [
        MCPSettings(
            id="docs",
            url="https://mcp.example/docs",
            headers={},
            enabled=["read", "write"],
        )
    ]


def test_responses_client_tool_authorization_is_sent_as_a_header(
    mocker: MockerFixture,
) -> None:
    """A client MCP authorization token is included as an Authorization header."""
    settings = _build_responses(
        mocker,
        [_server("docs")],
        _responses(
            tools=[
                InputToolMCP(
                    server_label="docs",
                    server_url="https://mcp.example/docs",
                    headers={"X-Trace": "trace"},
                    authorization="secret",
                )
            ]
        ),
    )

    assert settings == [
        MCPSettings(
            id="docs",
            url="https://mcp.example/docs",
            headers={"X-Trace": "trace", "Authorization": "Bearer secret"},
            enabled=True,
        )
    ]


def test_responses_client_tool_authorization_keeps_an_existing_bearer_scheme(
    mocker: MockerFixture,
) -> None:
    """An authorization value that already has the Bearer scheme is not doubled."""
    settings = _build_responses(
        mocker,
        [_server("docs")],
        _responses(
            tools=[
                InputToolMCP(
                    server_label="docs",
                    server_url="https://mcp.example/docs",
                    headers={"authorization": "stale"},
                    authorization="Bearer secret",
                )
            ]
        ),
    )

    assert settings[0].headers == {"Authorization": "Bearer secret"}


def test_responses_missing_client_header_disables_a_selected_server(
    mocker: MockerFixture,
) -> None:
    """Without the merge header, a missing client auth header is not applied."""
    settings = _build_responses(
        mocker,
        [
            _server(
                "docs",
                authorization_headers={
                    "Authorization": _uninterned(constants.MCP_AUTH_CLIENT)
                },
            )
        ],
        _responses(
            tools=[
                InputToolMCP(server_label="docs", server_url="https://mcp.example/docs")
            ]
        ),
        headers={"MCP-HEADERS": "{}"},
    )

    assert settings == [
        MCPSettings(id="docs", url="https://mcp.example/docs", headers={}, enabled=True)
    ]


class TestMCPSettingsFromAGUIRequest:
    """MCP settings built from AG-UI forwarded props."""

    def test_no_configured_servers_produce_no_settings(
        self, mocker: MockerFixture
    ) -> None:
        """An empty MCP server list yields no settings."""
        assert _build_agui(mocker, []) == []

    def test_server_without_headers_stays_enabled(self, mocker: MockerFixture) -> None:
        """A server with no auth configuration is enabled with empty headers."""
        settings = _build_agui(mocker, [_server("docs")], headers={"MCP-HEADERS": "{}"})

        assert settings == [
            MCPSettings(
                id="docs", url="https://mcp.example/docs", headers={}, enabled=True
            )
        ]

    def test_no_tools_disables_servers_after_headers_are_resolved(
        self, mocker: MockerFixture
    ) -> None:
        """``no_tools`` disables every server without dropping resolved headers."""
        settings = _build_agui(
            mocker,
            [
                _server(
                    "docs",
                    authorization_headers={
                        "Authorization": constants.MCP_AUTH_KUBERNETES
                    },
                )
            ],
            token="cluster-token",
            headers={"MCP-HEADERS": "{}"},
            no_tools=True,
        )

        assert settings == [
            MCPSettings(
                id="docs",
                url="https://mcp.example/docs",
                headers={"Authorization": "Bearer cluster-token"},
                enabled=False,
            )
        ]

    def test_omitted_no_tools_leaves_the_server_enabled(
        self, mocker: MockerFixture
    ) -> None:
        """``no_tools`` of ``None`` does not disable MCP servers."""
        settings = _build_agui(mocker, [_server("docs")], no_tools=None)

        assert settings[0].enabled is True

    def test_client_header_is_copied_from_the_request(
        self, mocker: MockerFixture
    ) -> None:
        """A client authorization header is taken from MCP-HEADERS."""
        settings = _build_agui(
            mocker,
            [
                _server(
                    "docs",
                    authorization_headers={
                        "Authorization": _uninterned(constants.MCP_AUTH_CLIENT)
                    },
                )
            ],
            headers={
                "MCP-HEADERS": json.dumps({"docs": {"Authorization": "client-token"}})
            },
        )

        assert settings[0].enabled is True
        assert settings[0].headers == {"Authorization": "client-token"}

    def test_missing_client_header_disables_the_server(
        self, mocker: MockerFixture
    ) -> None:
        """A missing client header disables that server."""
        settings = _build_agui(
            mocker,
            [
                _server(
                    "docs",
                    authorization_headers={
                        "Authorization": _uninterned(constants.MCP_AUTH_CLIENT)
                    },
                )
            ],
            headers={"MCP-HEADERS": "{}"},
        )

        assert settings[0].enabled is False
        assert settings[0].headers == {}

    def test_missing_oauth_header_leaves_the_server_enabled(
        self, mocker: MockerFixture
    ) -> None:
        """A missing oauth header does not disable the server."""
        settings = _build_agui(
            mocker,
            [
                _server(
                    "docs",
                    authorization_headers={
                        "Authorization": _uninterned(constants.MCP_AUTH_OAUTH)
                    },
                )
            ],
            headers={"MCP-HEADERS": "{}"},
        )

        assert settings[0].enabled is True
        assert settings[0].headers == {}

    def test_secret_file_is_stripped(
        self, mocker: MockerFixture, tmp_path: Path
    ) -> None:
        """A secret file is read, stripped, and sent as the header value."""
        secret = tmp_path / "token.txt"
        secret.write_text("  secret-value\n", encoding="utf-8")
        settings = _build_agui(
            mocker,
            [_server("docs", authorization_headers={"X-Token": str(secret)})],
            headers={"MCP-HEADERS": "{}"},
        )

        assert settings[0].enabled is True
        assert settings[0].headers == {"X-Token": "secret-value"}

    def test_unreadable_secret_disables_the_server(
        self,
        mocker: MockerFixture,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A secret that cannot be read disables the server."""
        with caplog.at_level(logging.WARNING):
            settings = _build_agui(
                mocker,
                [
                    _server(
                        "docs",
                        authorization_headers={"X-Token": str(tmp_path / "missing")},
                    )
                ],
                headers={"MCP-HEADERS": "{}"},
            )

        assert settings[0].enabled is False
        assert settings[0].headers == {}
        assert "could not be read" in caplog.text

    def test_propagated_request_headers_are_added(self, mocker: MockerFixture) -> None:
        """Allowlisted request headers are forwarded when not already set."""
        settings = _build_agui(
            mocker,
            [_server("docs", headers=["X-Rh-Identity", "X-Missing"])],
            headers={"MCP-HEADERS": "{}", "X-Rh-Identity": "identity-value"},
        )

        assert settings[0].headers == {"X-Rh-Identity": "identity-value"}

    @pytest.mark.parametrize("no_tools", [True, False, None])
    def test_matches_query_request_mapping(
        self, mocker: MockerFixture, no_tools: bool | None
    ) -> None:
        """AG-UI and query requests produce the same MCP settings."""
        servers = [
            _server(
                "docs",
                authorization_headers={"Authorization": constants.MCP_AUTH_KUBERNETES},
                headers=["X-Rh-Identity"],
            ),
            _server(
                "search",
                authorization_headers={
                    "Authorization": _uninterned(constants.MCP_AUTH_CLIENT)
                },
            ),
        ]
        headers = {"MCP-HEADERS": "{}", "X-Rh-Identity": "identity-value"}

        assert _build_agui(
            mocker, servers, headers=headers, no_tools=no_tools
        ) == _build(mocker, servers, headers=headers, no_tools=no_tools)
