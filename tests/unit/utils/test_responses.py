"""Unit tests for utils/responses.py functions."""

# pylint: disable=line-too-long,too-many-lines

import base64
import json
from pathlib import Path
from typing import Any, Optional, cast

import pytest
from fastapi import HTTPException
from ogx_api.openai_responses import (
    AllowedToolsFilter,
    OpenAIResponseInputToolChoiceAllowedTools,
    OpenAIResponseMessage,
    OpenAIResponseObject,
    OpenAIResponseReasoning,
)
from ogx_api.openai_responses import ApprovalFilter as OgxApprovalFilter
from ogx_api.openai_responses import (
    OpenAIResponseInputMessageContentFile as InputFilePart,
)
from ogx_api.openai_responses import (
    OpenAIResponseInputMessageContentText as InputTextPart,
)
from ogx_api.openai_responses import (
    OpenAIResponseInputToolChoiceFileSearch as ToolChoiceFileSearch,
)
from ogx_api.openai_responses import (
    OpenAIResponseInputToolChoiceMode as ToolChoiceMode,
)
from ogx_api.openai_responses import (
    OpenAIResponseInputToolFileSearch as InputToolFileSearch,
)
from ogx_api.openai_responses import (
    OpenAIResponseInputToolFunction as InputToolFunction,
)
from ogx_api.openai_responses import (
    OpenAIResponseInputToolWebSearch as InputToolWebSearch,
)
from ogx_api.openai_responses import (
    OpenAIResponseMCPApprovalRequest as MCPApprovalRequest,
)
from ogx_api.openai_responses import (
    OpenAIResponseMCPApprovalResponse as MCPApprovalResponse,
)
from ogx_api.openai_responses import (
    OpenAIResponseOutputMessageFileSearchToolCall as FileSearchCall,
)
from ogx_api.openai_responses import (
    OpenAIResponseOutputMessageFunctionToolCall as FunctionCall,
)
from ogx_api.openai_responses import (
    OpenAIResponseOutputMessageMCPCall as MCPCall,
)
from ogx_api.openai_responses import (
    OpenAIResponseOutputMessageMCPListTools as MCPListTools,
)
from ogx_api.openai_responses import (
    OpenAIResponseOutputMessageWebSearchToolCall as WebSearchCall,
)
from ogx_client import ApiException
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from pydantic import AnyUrl, BaseModel
from pytest_mock import MockerFixture

import constants
from models.api.requests import QueryRequest
from models.common.query import Attachment
from models.common.responses.types import InputTool, InputToolMCP
from models.common.turn_summary import TurnSummary
from models.config import (
    ApprovalFilter,
    InferenceConfiguration,
    ModelContextProtocolServer,
    RagStore,
    SkillsConfiguration,
)
from models.database.conversations import UserConversation
from tests.unit.conftest import (
    make_openai_model,
    make_openai_models_list_response,
    mock_async_ogx_client,
)
from utils.otel_tracing import SpanAttributes, SpanEvents
from utils.query import normalize_vertex_ai_model_id
from utils.responses import (
    _build_chunk_attributes,
    _build_okp_doc_url,
    _merge_tools,
    apply_mcp_headers_to_explicit_tools,
    apply_reasoning_for_resolved_tools,
    build_mcp_tool_call_from_arguments_done,
    build_tool_call_summary,
    build_tool_result_from_mcp_output_item_done,
    build_turn_summary,
    check_model_configured,
    create_new_conversation,
    extract_attachments_text,
    extract_rag_chunks_from_file_search_item,
    extract_shield_moderation_text,
    extract_text_from_response_item,
    extract_text_from_response_items,
    extract_token_usage,
    extract_vector_store_ids_from_tools,
    filter_tools_by_allowed_entries,
    get_mcp_tools,
    get_rag_tools,
    get_shield_moderation_input,
    get_topic_summary,
    get_vector_store_ids,
    get_zero_usage,
    is_server_deployed_output,
    maybe_get_topic_summary,
    model_reasoning_enabled_by_default,
    parse_arguments_string,
    parse_rag_chunks,
    parse_referenced_documents,
    prepare_responses_params,
    prepare_tools,
    resolve_client_tool_choice,
    resolve_source_for_result,
    resolve_tool_choice,
    resolve_vector_store_ids,
    select_model_for_responses,
)


class MockOutputItem:  # pylint: disable=too-few-public-methods
    """Mock Responses API output item."""

    def __init__(
        self,
        item_type: Optional[str] = None,
        role: Optional[str] = None,
        content: Any = None,
    ) -> None:
        # Use setattr to avoid conflict with built-in 'type'
        self.type = item_type
        self.role = role
        self.content = content


class MockContentPart:  # pylint: disable=too-few-public-methods
    """Mock content part for message content."""

    def __init__(
        self,
        text: Optional[str] = None,
        refusal: Optional[str] = None,
        part_type: Optional[str] = None,
    ) -> None:
        self.text = text
        self.refusal = refusal
        if part_type:
            self.type = part_type
        elif text:
            self.type = "output_text"
        elif refusal:
            self.type = "refusal"


def make_output_item(
    item_type: Optional[str] = None, role: Optional[str] = None, content: Any = None
) -> MockOutputItem:
    """Create a mock Responses API output item.

    Args:
        item_type: The type of the output item (e.g., "message", "function_call")
        role: The role of the message (e.g., "assistant", "user")
        content: The content of the message (can be str, list, or None)

    Returns:
        MockOutputItem: Mock object with type, role, and content attributes

    """
    return MockOutputItem(item_type=item_type, role=role, content=content)


def make_content_part(
    text: Optional[str] = None,
    refusal: Optional[str] = None,
    part_type: Optional[str] = None,
) -> MockContentPart:
    """Create a mock content part for message content.

    Args:
        text: Text content of the part
        refusal: Refusal message content
        part_type: Type of the content part ("output_text" or "refusal")

    Returns:
        MockContentPart: Mock object with text and/or refusal attributes

    """
    return MockContentPart(text=text, refusal=refusal, part_type=part_type)


@pytest.mark.parametrize(
    ("item_type", "role", "content", "expected"),
    [
        # Non-message types should return empty string
        ("function_call", "assistant", "some text", ""),
        ("file_search_call", "assistant", "some text", ""),
        (None, "assistant", "some text", ""),
        # Message type extracts content regardless of role (input or output)
        ("message", "user", "some text", "some text"),
        ("message", "assistant", "Hello, world!", "Hello, world!"),
        ("message", "assistant", "", ""),
    ],
    ids=[
        "function_call_type_returns_empty",
        "file_search_call_type_returns_empty",
        "none_type_returns_empty",
        "user_message_extracts_content",
        "valid_string_content",
        "empty_string_content",
    ],
)
def test_extract_text_basic_cases(
    item_type: str, role: str, content: Any, expected: str
) -> None:
    """Test basic extraction cases for different types, roles, and simple content.

    Extraction works for both input and output items; role is not filtered.
    """
    output_item = make_output_item(item_type=item_type, role=role, content=content)
    result = extract_text_from_response_item(output_item)  # type: ignore[arg-type]
    assert result == expected


@pytest.mark.parametrize(
    ("content_parts", "expected"),
    [
        # Empty list
        ([], ""),
        # List with make_content_part objects containing text (with type="output_text")
        (
            [make_content_part(text="Part 1"), make_content_part(text=" Part 2")],
            "Part 1 Part 2",
        ),
        ([make_content_part(text="Only text")], "Only text"),
        # List with make_content_part objects containing refusal (with type="refusal")
        (
            [make_content_part(refusal="I cannot help with that")],
            "I cannot help with that",
        ),
        (
            [
                make_content_part(text="Some text"),
                make_content_part(refusal=" but I refuse"),
            ],
            "Some text but I refuse",
        ),
    ],
    ids=[
        "empty_list",
        "list_of_objects_with_text",
        "single_object_with_text",
        "object_with_refusal",
        "mixed_text_and_refusal_objects",
    ],
)
def test_extract_text_list_content(content_parts: list[Any], expected: str) -> None:
    """Test extraction from list-based content with various part types.

    Args:
        content_parts: List of content parts (strings, objects, dicts)
        expected: Expected concatenated text result

    """
    output_item = make_output_item(
        item_type="message", role="assistant", content=content_parts
    )
    result = extract_text_from_response_item(output_item)  # type: ignore[arg-type]
    assert result == expected


def test_extract_text_with_real_world_structure() -> None:
    """Test extraction with a structure mimicking real Responses API output.

    This test simulates a typical response structure with multiple content parts
    including text and potential refusals.
    """
    # Simulate a real-world response with multiple content parts
    content = [
        make_content_part(text="I can help you with that. "),
        make_content_part(text="Here's the information you requested: "),
        make_content_part(text="The answer is 42."),
    ]

    output_item = make_output_item(
        item_type="message", role="assistant", content=content
    )
    result = extract_text_from_response_item(output_item)

    expected = "I can help you with that. Here's the information you requested: The answer is 42."
    assert result == expected


def test_extract_text_preserves_order() -> None:
    """Test that content parts are concatenated in the correct order.

    Verifies that the order of content parts is preserved during extraction.
    """
    content = [
        make_content_part(text="First"),
        make_content_part(text=" Second"),
        make_content_part(text=" Third"),
        make_content_part(text=" Fourth"),
    ]

    output_item = make_output_item(
        item_type="message", role="assistant", content=content
    )
    result = extract_text_from_response_item(output_item)

    assert result == "First Second Third Fourth"


def test_extract_text_with_refusal_content() -> None:
    """Test extraction with refusal content parts.

    Verifies that refusal type content parts are properly extracted.
    """
    content = [
        make_content_part(refusal="I understand your request, "),
        make_content_part(refusal="but I cannot help with that."),
    ]

    output_item = make_output_item(
        item_type="message", role="assistant", content=content
    )
    result = extract_text_from_response_item(output_item)

    assert result == "I understand your request, but I cannot help with that."


class TestGetVectorStoreIds:
    """Tests for vector store discovery."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("store_ids", [[], ["vs-1"]])
    async def test_explicit_ids_skip_backend_listing(
        self, store_ids: list[str], mocker: MockerFixture
    ) -> None:
        """Use request IDs directly, including an explicit empty list."""
        client = mocker.Mock()
        client.vector_stores.list = mocker.AsyncMock()

        assert await get_vector_store_ids(client, store_ids) == store_ids
        client.vector_stores.list.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_lists_stores_when_ids_are_omitted(
        self, mocker: MockerFixture
    ) -> None:
        """Return all discovered IDs in the order supplied by OGX."""
        client = mocker.Mock()
        client.vector_stores.list = mocker.AsyncMock(
            return_value=[mocker.Mock(id="store-a"), mocker.Mock(id="store-b")]
        )

        assert await get_vector_store_ids(client) == ["store-a", "store-b"]
        client.vector_stores.list.assert_awaited_once_with()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("backend_status", "http_status"), [(None, 503), (400, 500)]
    )
    async def test_translates_listing_errors(
        self, mocker: MockerFixture, backend_status: int | None, http_status: int
    ) -> None:
        """Map connection and API errors to their respective HTTP responses."""
        client = mocker.Mock()
        client.vector_stores.list = mocker.AsyncMock(
            side_effect=ApiException(status=backend_status, reason="Listing failed")
        )

        with pytest.raises(HTTPException) as exc_info:
            await get_vector_store_ids(client)

        assert exc_info.value.status_code == http_status


class TestExtractTextFromResponseItems:
    """Test cases for extract_text_from_response_items function."""

    def test_extract_text_from_response_items_none(self) -> None:
        """Test extract_text_from_response_items returns empty string for None."""
        result = extract_text_from_response_items(None)
        assert result == ""

    def test_extract_text_from_response_items_empty_list(self) -> None:
        """Test extract_text_from_response_items returns empty string for empty list."""
        result = extract_text_from_response_items([])
        assert result == ""

    def test_extract_text_from_response_items_single_item(self) -> None:
        """Test extract_text_from_response_items with a single message item."""
        output_item = make_output_item(
            item_type="message", role="assistant", content="Hello world"
        )
        result = extract_text_from_response_items([output_item])
        assert result == "Hello world"

    def test_extract_text_from_response_items_multiple_items(self) -> None:
        """Test extract_text_from_response_items with multiple message items."""
        item1 = make_output_item(
            item_type="message", role="assistant", content="First message"
        )
        item2 = make_output_item(
            item_type="message", role="assistant", content="Second message"
        )
        result = extract_text_from_response_items([item1, item2])
        assert result == "First message Second message"

    def test_extract_text_from_response_items_filters_non_messages(self) -> None:
        """Test extract_text_from_response_items filters out non-message items."""
        item1 = make_output_item(
            item_type="message", role="assistant", content="Valid message"
        )
        item2 = make_output_item(
            item_type="function_call", role="assistant", content="Should be ignored"
        )
        result = extract_text_from_response_items([item1, item2])
        assert result == "Valid message"

    def test_extract_text_from_response_items_includes_all_roles(self) -> None:
        """Test extract_text_from_response_items extracts from all message roles."""
        item1 = make_output_item(
            item_type="message", role="assistant", content="Assistant message"
        )
        item2 = make_output_item(
            item_type="message", role="user", content="User message"
        )
        result = extract_text_from_response_items([item1, item2])
        # All message items are included (generalizes for input and output)
        assert result == "Assistant message User message"

    def test_extract_text_from_response_items_with_list_content(self) -> None:
        """Test extract_text_from_response_items with list-based content."""
        content = [
            make_content_part(text="Part 1"),
            make_content_part(text="Part 2"),
        ]
        output_item = make_output_item(
            item_type="message", role="assistant", content=content
        )
        result = extract_text_from_response_items([output_item])
        assert result == "Part 1 Part 2"


class TestGetShieldModerationInput:
    """Test cases for get_shield_moderation_input windowing."""

    @staticmethod
    def _msg(
        role: str, content: str, *, item_id: Optional[str] = None
    ) -> OpenAIResponseMessage:
        """Build a real OpenAIResponseMessage for windowing tests."""
        return OpenAIResponseMessage(
            role=cast("Any", role), content=content, id=item_id
        )

    def test_flag_false_returns_full_input(self) -> None:
        """When after_last_refusal is False, return the full input unchanged."""
        items = [
            self._msg("user", "blocked"),
            self._msg("assistant", "refusal", item_id="modr-1"),
            self._msg("user", "clean"),
        ]
        assert get_shield_moderation_input(items, after_last_refusal=False) is items

    def test_string_input_unchanged(self) -> None:
        """String input is returned unchanged even when the flag is set."""
        assert get_shield_moderation_input("hello", after_last_refusal=True) == "hello"

    def test_no_modr_item_returns_full_list(self) -> None:
        """Without a modr- item, return the full list when the flag is set."""
        items = [
            self._msg("user", "one"),
            self._msg("assistant", "two", item_id="resp_1"),
            self._msg("user", "three"),
        ]
        assert get_shield_moderation_input(items, after_last_refusal=True) is items

    def test_windows_after_last_modr_item(self) -> None:
        """Return only items after the last modr- refusal when the flag is set."""
        items = [
            self._msg("user", "blocked"),
            self._msg("assistant", "refusal", item_id="modr-1"),
            self._msg("user", "clean follow-up"),
        ]
        window = get_shield_moderation_input(items, after_last_refusal=True)
        assert isinstance(window, list)
        assert len(window) == 1
        assert extract_text_from_response_items(window) == "clean follow-up"

    def test_uses_last_modr_when_multiple(self) -> None:
        """When multiple modr- items exist, window after the last one."""
        items = [
            self._msg("user", "bad-1"),
            self._msg("assistant", "refusal-1", item_id="modr-1"),
            self._msg("user", "bad-2"),
            self._msg("assistant", "refusal-2", item_id="modr-2"),
            self._msg("user", "clean"),
        ]
        window = get_shield_moderation_input(items, after_last_refusal=True)
        assert isinstance(window, list)
        assert len(window) == 1
        assert extract_text_from_response_items(window) == "clean"

    def test_empty_suffix_when_modr_is_last(self) -> None:
        """When the last item is a modr- refusal, return an empty list."""
        items = [
            self._msg("user", "blocked"),
            self._msg("assistant", "refusal", item_id="modr-1"),
        ]
        window = get_shield_moderation_input(items, after_last_refusal=True)
        assert not window

    def test_extract_shield_moderation_text_windows_suffix(self) -> None:
        """extract_shield_moderation_text returns text only from the windowed suffix."""
        items = [
            self._msg("user", "blocked earlier"),
            self._msg("assistant", "refusal", item_id="modr-1"),
            self._msg("user", "What is Kubernetes?"),
        ]
        text = extract_shield_moderation_text(items, after_last_refusal=True)
        assert text.startswith("What is Kubernetes?")
        assert "blocked earlier" not in text

    def test_extract_shield_moderation_text_string_input(self) -> None:
        """String input is moderated as-is (plus empty attachments suffix)."""
        assert extract_shield_moderation_text("hello") == "hello\n\n"


class TestGetRAGTools:
    """Test cases for get_rag_tools utility function."""

    def test_get_rag_tools_empty_list(self) -> None:
        """Test get_rag_tools returns empty list for empty vector store IDs."""
        assert not get_rag_tools([])

    def test_get_rag_tools_with_vector_stores(self) -> None:
        """Test get_rag_tools returns correct tool format for vector stores."""
        tools = get_rag_tools(["db1", "db2"])
        assert isinstance(tools, list)
        assert len(tools) == 1
        assert tools[0].type == "file_search"
        assert tools[0].vector_store_ids == ["db1", "db2"]
        assert tools[0].max_num_results == 10


class TestGetMCPTools:
    """Test cases for get_mcp_tools utility function."""

    @pytest.mark.asyncio
    async def test_get_mcp_tools_without_auth(self, mocker: MockerFixture) -> None:
        """Test get_mcp_tools with servers without authorization headers."""
        servers_no_auth = [
            ModelContextProtocolServer(
                name="fs", url="http://localhost:3000", provider_id="mcp"
            ),
            ModelContextProtocolServer(
                name="git", url="https://git.example.com/mcp", provider_id="mcp"
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers_no_auth
        mocker.patch("utils.responses.configuration", mock_config)

        tools_no_auth = await get_mcp_tools(token=None)
        assert len(tools_no_auth) == 2
        assert tools_no_auth[0].type == "mcp"
        assert tools_no_auth[0].server_label == "fs"
        assert tools_no_auth[0].server_url == "http://localhost:3000"
        assert tools_no_auth[0].headers is None
        assert all(tool.require_approval == "never" for tool in tools_no_auth)

    @pytest.mark.asyncio
    async def test_get_mcp_tools_require_approval_always(
        self, mocker: MockerFixture
    ) -> None:
        """Test get_mcp_tools passes require_approval='always' from config."""
        server = ModelContextProtocolServer(
            name="strict",
            url="http://localhost:3000",
            provider_id="mcp",
            require_approval="always",
        )
        mock_config = mocker.Mock()
        mock_config.mcp_servers = [server]
        mocker.patch("utils.responses.configuration", mock_config)

        tools = await get_mcp_tools(token=None)
        assert len(tools) == 1
        assert tools[0].require_approval == "always"

    @pytest.mark.asyncio
    async def test_get_mcp_tools_require_approval_filter(
        self, mocker: MockerFixture
    ) -> None:
        """Test get_mcp_tools translates ApprovalFilter to OGX format."""
        server = ModelContextProtocolServer(
            name="github",
            url="http://localhost:3000",
            provider_id="mcp",
            require_approval=ApprovalFilter(
                always=["create_issue"],
                never=["list_repos"],
            ),
        )
        mock_config = mocker.Mock()
        mock_config.mcp_servers = [server]
        mocker.patch("utils.responses.configuration", mock_config)

        tools = await get_mcp_tools(token=None)
        assert len(tools) == 1
        assert isinstance(tools[0].require_approval, OgxApprovalFilter)
        assert tools[0].require_approval.always == ["create_issue"]
        assert tools[0].require_approval.never == ["list_repos"]

    @pytest.mark.asyncio
    async def test_get_mcp_tools_with_kubernetes_auth(
        self, mocker: MockerFixture
    ) -> None:
        """Test get_mcp_tools with kubernetes auth."""
        servers_k8s = [
            ModelContextProtocolServer(
                name="k8s-server",
                url="http://localhost:3000",
                authorization_headers={"Authorization": "kubernetes"},
                provider_id="x",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers_k8s
        mocker.patch("utils.responses.configuration", mock_config)
        tools_k8s = await get_mcp_tools(token="user-k8s-token")
        assert len(tools_k8s) == 1
        # The Bearer scheme is stripped here since OGX adds its own "Bearer "
        # prefix before forwarding the token to the MCP server; passing the
        # scheme through would result in a duplicated "Bearer Bearer <token>".
        assert tools_k8s[0].authorization == "user-k8s-token"

    @pytest.mark.asyncio
    async def test_get_mcp_tools_with_mcp_headers(self, mocker: MockerFixture) -> None:
        """Test get_mcp_tools with client-provided headers."""
        servers = [
            ModelContextProtocolServer(
                name="fs",
                url="http://localhost:3000",
                authorization_headers={"Authorization": "client", "X-Custom": "client"},
                provider_id="x",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        mcp_headers = {
            "fs": {
                "Authorization": "client-provided-token",
                "X-Custom": "custom-value",
            }
        }
        tools = await get_mcp_tools(token=None, mcp_headers=mcp_headers)
        assert len(tools) == 1
        assert tools[0].headers == {
            "X-Custom": "custom-value",
        }
        assert tools[0].authorization == "client-provided-token"

        # Test with mcp_headers=None (server should be skipped)
        tools_no_headers = await get_mcp_tools(token=None, mcp_headers=None)
        assert len(tools_no_headers) == 0

    @pytest.mark.asyncio
    async def test_get_mcp_tools_client_auth_no_mcp_headers(
        self, mocker: MockerFixture
    ) -> None:
        """Test get_mcp_tools skips server when mcp_headers is None and server requires client auth."""
        servers = [
            ModelContextProtocolServer(
                name="client-auth-server",
                url="http://localhost:3000",
                authorization_headers={"X-Custom": "client"},
                provider_id="x",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        # When mcp_headers is None and server requires client auth,
        # should return None for that header
        # This tests the specific path at line 391
        tools = await get_mcp_tools(token=None, mcp_headers=None)
        # Server should be skipped because it requires client auth but mcp_headers is None
        assert len(tools) == 0

    @pytest.mark.asyncio
    async def test_get_mcp_tools_client_auth_missing_server_in_headers(
        self, mocker: MockerFixture
    ) -> None:
        """Test get_mcp_tools skips server when mcp_headers doesn't contain server name."""
        servers = [
            ModelContextProtocolServer(
                name="client-auth-server",
                url="http://localhost:3000",
                authorization_headers={"X-Custom": "client"},
                provider_id="x",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        # mcp_headers exists but doesn't contain this server name
        # This tests the specific path at line 394
        mcp_headers = {"other-server": {"X-Custom": "value"}}
        tools = await get_mcp_tools(token=None, mcp_headers=mcp_headers)
        # Server should be skipped because mcp_headers doesn't contain this server
        assert len(tools) == 0

    @pytest.mark.asyncio
    async def test_get_mcp_tools_with_static_headers(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        """Test get_mcp_tools with static headers from config files."""
        secret_file = tmp_path / "token.txt"
        secret_file.write_text("static-secret-token")

        servers = [
            ModelContextProtocolServer(
                name="server1",
                url="http://localhost:3000",
                authorization_headers={"Authorization": str(secret_file)},
                provider_id="x",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        tools = await get_mcp_tools(token=None)
        assert len(tools) == 1
        assert tools[0].authorization == "static-secret-token"

    @pytest.mark.asyncio
    async def test_get_mcp_tools_with_mixed_headers(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        """Test get_mcp_tools with mixed header types."""
        secret_file = tmp_path / "api-key.txt"
        secret_file.write_text("secret-api-key")

        servers = [
            ModelContextProtocolServer(
                name="mixed-server",
                url="http://localhost:3000",
                authorization_headers={
                    "Authorization": "kubernetes",
                    "X-API-Key": str(secret_file),
                    "X-Custom": "client",
                },
                provider_id="x",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        mcp_headers = {
            "mixed-server": {
                "X-Custom": "client-custom-value",
            }
        }

        tools = await get_mcp_tools(token="k8s-token", mcp_headers=mcp_headers)
        assert len(tools) == 1
        assert tools[0].authorization == "k8s-token"
        assert tools[0].headers == {
            "X-API-Key": "secret-api-key",
            "X-Custom": "client-custom-value",
        }

    @pytest.mark.asyncio
    async def test_get_mcp_tools_skips_server_with_missing_auth(
        self, mocker: MockerFixture
    ) -> None:
        """Test that servers with required but unavailable auth headers are skipped."""
        servers = [
            ModelContextProtocolServer(
                name="missing-k8s-auth",
                url="http://localhost:3001",
                authorization_headers={"Authorization": "kubernetes"},
                provider_id="x",
            ),
            ModelContextProtocolServer(
                name="missing-client-auth",
                url="http://localhost:3002",
                authorization_headers={"X-Token": "client"},
                provider_id="x",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        tools = await get_mcp_tools(token=None, mcp_headers=None)
        assert len(tools) == 0

    @pytest.mark.asyncio
    async def test_get_mcp_tools_includes_server_without_auth(
        self, mocker: MockerFixture
    ) -> None:
        """Test that servers without auth config are always included."""
        servers = [
            ModelContextProtocolServer(
                name="public-server",
                url="http://localhost:3000",
                authorization_headers={},
                provider_id="x",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        tools = await get_mcp_tools(token=None, mcp_headers=None)
        assert len(tools) == 1
        assert tools[0].server_label == "public-server"
        assert tools[0].headers is None

    @pytest.mark.asyncio
    async def test_get_mcp_tools_with_propagated_headers(
        self, mocker: MockerFixture
    ) -> None:
        """Test get_mcp_tools propagates allowlisted headers from the incoming request."""
        servers = [
            ModelContextProtocolServer(
                name="rbac",
                url="http://rbac:8080",
                headers=["x-rh-identity", "x-request-id"],
                provider_id="provider",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        request_headers = {
            "x-rh-identity": "encoded-identity",
            "x-request-id": "req-456",
            "content-type": "application/json",
        }
        tools = await get_mcp_tools(
            token=None, mcp_headers=None, request_headers=request_headers
        )
        assert len(tools) == 1
        assert tools[0].headers == {
            "x-rh-identity": "encoded-identity",
            "x-request-id": "req-456",
        }

    @pytest.mark.asyncio
    async def test_get_mcp_tools_propagated_authorization_strips_bearer_scheme(
        self, mocker: MockerFixture
    ) -> None:
        """Regression test for a duplicated 'Bearer Bearer <token>' MCP header.

        When an MCP server allowlists the incoming ``Authorization`` header
        via ``headers: [Authorization]`` (no ``authorization_headers``
        config), the propagated value already includes the ``Bearer``
        scheme. Since OGX's MCP ``authorization`` field expects a raw token
        and adds its own ``Bearer `` prefix, the scheme must be stripped
        before it is assigned to that field, or the downstream MCP server
        receives ``Authorization: Bearer Bearer <token>``.
        """
        servers = [
            ModelContextProtocolServer(
                name="subscription-watch",
                url="http://subscription-watch:8080",
                headers=["Authorization"],
                provider_id="provider",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        request_headers = {"Authorization": "Bearer user-jwt-token"}
        tools = await get_mcp_tools(
            token=None, mcp_headers=None, request_headers=request_headers
        )
        assert len(tools) == 1
        assert tools[0].authorization == "user-jwt-token"
        assert tools[0].headers is None

    @pytest.mark.asyncio
    async def test_get_mcp_tools_propagated_headers_do_not_overwrite_auth_headers(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        """Test that propagated headers do not overwrite authorization_headers."""
        secret_file = tmp_path / "token.txt"
        secret_file.write_text("secret-token")

        servers = [
            ModelContextProtocolServer(
                name="rbac",
                url="http://rbac:8080",
                authorization_headers={"Authorization": str(secret_file)},
                headers=["Authorization", "x-rh-identity"],
                provider_id="provider",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        request_headers = {
            "authorization": "request-auth-value",
            "x-rh-identity": "identity-value",
        }
        tools = await get_mcp_tools(
            token=None, mcp_headers=None, request_headers=request_headers
        )
        assert len(tools) == 1
        # Authorization from authorization_headers goes to tool's authorization field
        assert tools[0].authorization == "secret-token"
        # x-rh-identity from propagated headers should be in headers
        assert tools[0].headers is not None
        assert tools[0].headers["x-rh-identity"] == "identity-value"

    @pytest.mark.asyncio
    async def test_get_mcp_tools_propagated_headers_missing_from_request(
        self, mocker: MockerFixture
    ) -> None:
        """Test that missing allowlisted headers are simply skipped, server not skipped."""
        servers = [
            ModelContextProtocolServer(
                name="rbac",
                url="http://rbac:8080",
                headers=["x-rh-identity", "x-missing"],
                provider_id="provider",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        request_headers = {
            "x-rh-identity": "identity-value",
        }
        tools = await get_mcp_tools(
            token=None, mcp_headers=None, request_headers=request_headers
        )
        assert len(tools) == 1
        assert tools[0].headers == {"x-rh-identity": "identity-value"}

    @pytest.mark.asyncio
    async def test_get_mcp_tools_propagated_headers_no_request_headers(
        self, mocker: MockerFixture
    ) -> None:
        """Test that propagated headers are skipped when request_headers is None."""
        servers = [
            ModelContextProtocolServer(
                name="rbac",
                url="http://rbac:8080",
                headers=["x-rh-identity"],
                provider_id="provider",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        tools = await get_mcp_tools(token=None, mcp_headers=None, request_headers=None)
        assert len(tools) == 1
        assert "headers" not in tools[0]

    @pytest.mark.asyncio
    async def test_get_mcp_tools_propagated_headers_additive_with_mcp_headers(
        self, mocker: MockerFixture
    ) -> None:
        """Test that propagated headers work alongside MCP-HEADERS (client mechanism)."""
        servers = [
            ModelContextProtocolServer(
                name="server1",
                url="http://server1:8080",
                authorization_headers={"Authorization": "client"},
                headers=["x-rh-identity"],
                provider_id="provider",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        mcp_hdrs = {"server1": {"Authorization": "Bearer client-token"}}
        request_headers = {"x-rh-identity": "identity-value"}

        tools = await get_mcp_tools(
            token=None, mcp_headers=mcp_hdrs, request_headers=request_headers
        )
        assert len(tools) == 1
        assert tools[0].authorization == "client-token"
        assert tools[0].headers == {"x-rh-identity": "identity-value"}

    @pytest.mark.asyncio
    async def test_get_mcp_tools_mixed_case_precedence(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        """Test case-insensitive precedence: auth header wins over propagated variant."""
        secret_file = tmp_path / "token.txt"
        secret_file.write_text("file-secret")

        servers = [
            ModelContextProtocolServer(
                name="rbac",
                url="http://rbac:8080",
                authorization_headers={"Authorization": str(secret_file)},
                headers=["authorization", "x-rh-identity"],
                provider_id="provider",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        request_headers = {
            "authorization": "request-value",
            "x-rh-identity": "identity-value",
        }
        tools = await get_mcp_tools(
            token=None, mcp_headers=None, request_headers=request_headers
        )
        assert len(tools) == 1
        # Auth header goes to tool's authorization field
        assert tools[0].authorization == "file-secret"
        # Propagated header should be in headers (Authorization not in headers)
        assert tools[0].headers is not None
        assert tools[0].headers["x-rh-identity"] == "identity-value"
        assert len(tools[0].headers) == 1


class TestInputToolMCPTypeDiscriminator:
    """Regression tests for RSPEED-3116.

    The OGX client SDK serializes pydantic instances with
    ``model_dump(exclude_unset=True)`` before sending them to the server.
    Because Pydantic v2 treats defaulted fields as "unset", the
    ``type: Literal['mcp'] = 'mcp'`` discriminator on the parent class is
    stripped from the wire payload unless we pass ``type='mcp'`` explicitly
    at every construction site. In library-client mode the resulting dict
    is revalidated against a discriminated union and raises
    ``union_tag_not_found``.
    """

    def test_input_tool_mcp_dump_excludes_unset_includes_type(self) -> None:
        """InputToolMCP must serialize 'type' under exclude_unset=True."""
        tool = InputToolMCP(
            type="mcp",
            server_label="okp",
            server_url="http://example.com",
        )

        dumped = tool.model_dump(exclude_unset=True)

        assert dumped.get("type") == "mcp"

    @pytest.mark.asyncio
    async def test_get_mcp_tools_sets_type_explicitly(
        self, mocker: MockerFixture
    ) -> None:
        """get_mcp_tools must produce instances whose dump retains 'type'."""
        servers = [
            ModelContextProtocolServer(
                name="okp", url="http://okp.example.com", provider_id="mcp"
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        tools = await get_mcp_tools(token=None)

        assert len(tools) == 1
        dumped = tools[0].model_dump(exclude_unset=True)
        assert dumped.get("type") == "mcp"

    @pytest.mark.asyncio
    async def test_apply_mcp_headers_preserves_type(
        self, mocker: MockerFixture
    ) -> None:
        """apply_mcp_headers_to_explicit_tools must keep 'type' explicitly set."""
        servers = [
            ModelContextProtocolServer(
                name="okp", url="http://okp.example.com", provider_id="mcp"
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        # Simulate an explicit tool that came in over the wire. Construct it
        # via the parent path (no explicit type=) so model_copy is the only
        # place 'type' could become set.
        explicit = InputToolMCP(
            server_label="okp",
            server_url="http://okp.example.com",
        )

        out = apply_mcp_headers_to_explicit_tools(
            [explicit], token=None, mcp_headers=None, request_headers=None
        )

        assert len(out) == 1
        dumped = out[0].model_dump(exclude_unset=True)
        assert dumped.get("type") == "mcp"

    def test_apply_mcp_headers_strips_bearer_from_propagated_authorization(
        self, mocker: MockerFixture
    ) -> None:
        """apply_mcp_headers_to_explicit_tools must strip the Bearer scheme.

        Same regression as ``test_get_mcp_tools_propagated_authorization_strips_bearer_scheme``
        but for the explicit-tools path: a propagated ``Authorization`` header
        must not retain its ``Bearer`` scheme when assigned to OGX's
        ``authorization`` field, or the MCP server receives a duplicated
        ``Bearer Bearer <token>`` header.
        """
        servers = [
            ModelContextProtocolServer(
                name="subscription-watch",
                url="http://subscription-watch:8080",
                headers=["Authorization"],
                provider_id="mcp",
            ),
        ]
        mock_config = mocker.Mock()
        mock_config.mcp_servers = servers
        mocker.patch("utils.responses.configuration", mock_config)

        explicit = InputToolMCP(
            server_label="subscription-watch",
            server_url="http://subscription-watch:8080",
        )

        out = apply_mcp_headers_to_explicit_tools(
            [explicit],
            token=None,
            mcp_headers=None,
            request_headers={"Authorization": "Bearer user-jwt-token"},
        )

        assert len(out) == 1
        assert out[0].authorization == "user-jwt-token"


def test_explicit_mcp_tool_without_required_auth_is_omitted(
    mocker: MockerFixture,
) -> None:
    """Omit the MCP tool when a required header cannot be resolved."""
    server = ModelContextProtocolServer(
        name="private",
        url="https://mcp.example.com",
        authorization_headers={"X-Token": "client"},
        provider_id="mcp",
    )
    mocker.patch("utils.responses.configuration", mocker.Mock(mcp_servers=[server]))
    private_tool = InputToolMCP(server_label=server.name, server_url=str(server.url))
    file_search = InputToolFileSearch(vector_store_ids=["vs-1"])

    assert apply_mcp_headers_to_explicit_tools([private_tool, file_search]) == [
        file_search
    ]


class TestGetTopicSummary:
    """Tests for get_topic_summary function."""

    @pytest.mark.asyncio
    async def test_get_topic_summary_success(self, mocker: MockerFixture) -> None:
        """Test successful topic summary generation."""
        mock_client = mock_async_ogx_client(mocker)
        mock_output_item = make_output_item(
            item_type="message", role="assistant", content="Topic Summary"
        )
        mock_response = mocker.Mock()
        mock_response.output = [mock_output_item]
        mock_client.responses.create = mocker.AsyncMock(return_value=mock_response)

        mocker.patch(
            "utils.responses.get_topic_summary_system_prompt", return_value="Summarize:"
        )
        mocker.patch("utils.responses.configuration", mocker.Mock())

        result = await get_topic_summary("test question", mock_client, "model1")
        assert result == "Topic Summary"
        mock_client.responses.create.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_topic_summary_empty_response(
        self, mocker: MockerFixture
    ) -> None:
        """Test topic summary with empty response."""
        mock_client = mock_async_ogx_client(mocker)
        mock_response = mocker.Mock()
        mock_response.output = []
        mock_client.responses.create = mocker.AsyncMock(return_value=mock_response)

        mocker.patch(
            "utils.responses.get_topic_summary_system_prompt", return_value="Summarize:"
        )
        mocker.patch("utils.responses.configuration", mocker.Mock())

        result = await get_topic_summary("test question", mock_client, "model1")
        assert result == ""

    @pytest.mark.asyncio
    async def test_get_topic_summary_connection_error(
        self, mocker: MockerFixture
    ) -> None:
        """Test topic summary raises HTTPException on connection error."""
        mock_client = mock_async_ogx_client(mocker)
        mock_client.responses.create = mocker.AsyncMock(
            side_effect=ApiException(status=None, reason="Connection failed")
        )

        mocker.patch(
            "utils.responses.get_topic_summary_system_prompt", return_value="Summarize:"
        )
        mocker.patch("utils.responses.configuration", mocker.Mock())

        with pytest.raises(HTTPException) as exc_info:
            await get_topic_summary("test question", mock_client, "model1")
        assert exc_info.value.status_code == 503

    @pytest.mark.asyncio
    async def test_get_topic_summary_api_error(self, mocker: MockerFixture) -> None:
        """Test topic summary raises HTTPException on API error."""
        mock_client = mock_async_ogx_client(mocker)
        # Create a mock exception that will be caught by except ApiException
        mock_error = ApiException(status=500, reason="API error")
        mock_client.responses.create = mocker.AsyncMock(side_effect=mock_error)

        mocker.patch(
            "utils.responses.get_topic_summary_system_prompt", return_value="Summarize:"
        )
        mocker.patch("utils.responses.configuration", mocker.Mock())
        mocker.patch(
            "utils.responses.handle_known_apistatus_errors",
            return_value=mocker.Mock(
                model_dump=lambda: {
                    "status_code": 500,
                    "detail": {"response": "Error", "cause": "API error"},
                }
            ),
        )

        with pytest.raises(HTTPException):
            await get_topic_summary("test question", mock_client, "model1")


class TestMaybeGetTopicSummaryOtel:
    """OpenTelemetry events/attributes for maybe_get_topic_summary."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("success", "expect_attr"),
        [(True, True), (False, False)],
    )
    async def test_emits_started_success_and_finished(
        self,
        success: bool,
        expect_attr: bool,
        mocker: MockerFixture,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Topic summary span records success attr and started/finished events."""
        tracer, exporter = otel
        mocker.patch("utils.responses.tracer", tracer)
        if success:
            mocker.patch(
                "utils.responses.get_topic_summary",
                new=mocker.AsyncMock(return_value="Topic"),
            )
            result = await maybe_get_topic_summary(
                True, "hello", mocker.AsyncMock(), "provider/model"
            )
            assert result == "Topic"
        else:
            mocker.patch(
                "utils.responses.get_topic_summary",
                new=mocker.AsyncMock(side_effect=RuntimeError("boom")),
            )
            with pytest.raises(RuntimeError, match="boom"):
                await maybe_get_topic_summary(
                    True, "hello", mocker.AsyncMock(), "provider/model"
                )

        span = next(
            span
            for span in exporter.get_finished_spans()
            if span.name == "topic.summary"
        )
        assert span.attributes is not None
        assert span.attributes[SpanAttributes.TOPIC_SUMMARY_SUCCESS] is expect_attr
        event_names = [event.name for event in span.events]
        assert SpanEvents.TOPIC_SUMMARY_TASK_STARTED in event_names
        assert SpanEvents.TOPIC_SUMMARY_TASK_FINISHED in event_names
        if success:
            assert event_names == [
                SpanEvents.TOPIC_SUMMARY_TASK_STARTED,
                SpanEvents.TOPIC_SUMMARY_TASK_FINISHED,
            ]
        else:
            assert event_names.index(
                SpanEvents.TOPIC_SUMMARY_TASK_STARTED
            ) < event_names.index(SpanEvents.TOPIC_SUMMARY_TASK_FINISHED)

    @pytest.mark.asyncio
    async def test_disabled_emits_no_span(
        self,
        mocker: MockerFixture,
        otel: tuple[Any, InMemorySpanExporter],
    ) -> None:
        """Disabled topic summary does not create a span."""
        tracer, exporter = otel
        mocker.patch("utils.responses.tracer", tracer)
        result = await maybe_get_topic_summary(
            False, "hello", mocker.AsyncMock(), "provider/model"
        )
        assert result is None
        assert not [
            s for s in exporter.get_finished_spans() if s.name == "topic.summary"
        ]


class TestModelReasoningEnabledByDefault:
    """Tests for model_reasoning_enabled_by_default."""

    def test_gpt_5_6_default_on(self) -> None:
        """gpt-5.6 reasons by default when reasoning is omitted."""
        assert model_reasoning_enabled_by_default("openai/gpt-5.6-terra") is True

    def test_o_series_default_on(self) -> None:
        """o-series models reason by default."""
        assert model_reasoning_enabled_by_default("openai/o3-mini") is True

    def test_gpt_5_4_opt_in(self) -> None:
        """gpt-5.4 defaults to reasoning off."""
        assert model_reasoning_enabled_by_default("openai/gpt-5.4") is False

    def test_gpt_5_chat_no_reasoning(self) -> None:
        """gpt-5-chat does not use reasoning."""
        assert model_reasoning_enabled_by_default("openai/gpt-5-chat-latest") is False

    def test_gpt_5_6_luna_default_on(self) -> None:
        """gpt-5.6-luna reasons by default when reasoning is omitted."""
        assert model_reasoning_enabled_by_default("openai/gpt-5.6-luna") is True

    def test_watsonx_nested_openai_model_id_not_reasoning_default(self) -> None:
        """WatsonX catalog ids must not prefix-match unrelated OpenAI profiles."""
        assert (
            model_reasoning_enabled_by_default("watsonx/openai/gpt-oss-120b") is False
        )


class TestApplyReasoningForResolvedTools:
    """Tests for apply_reasoning_for_resolved_tools."""

    _DEFAULT_ON_MODEL = "openai/gpt-5.6-terra"
    _OPT_IN_MODEL = "openai/gpt-5.4"
    _NON_REASONING_MODEL = "openai/gpt-5-chat-latest"

    @staticmethod
    def _sample_tools() -> list[InputTool]:
        return cast(
            "list[InputTool]",
            [InputToolFunction(name="lookup", parameters={"type": "object"})],
        )

    def test_preserves_reasoning_when_no_tools(self) -> None:
        """Keep caller reasoning when the resolved request has no tools."""
        reasoning = OpenAIResponseReasoning(effort="high")
        assert (
            apply_reasoning_for_resolved_tools(
                reasoning, None, self._DEFAULT_ON_MODEL, None
            )
            == reasoning
        )

    def test_preserves_none_reasoning_when_no_tools(self) -> None:
        """Leave reasoning unset when no tools are resolved."""
        assert (
            apply_reasoning_for_resolved_tools(None, None, self._DEFAULT_ON_MODEL, None)
            is None
        )

    def test_skips_reasoning_for_non_reasoning_model_with_tools(self) -> None:
        """Do not inject reasoning for models that do not use it."""
        assert (
            apply_reasoning_for_resolved_tools(
                None, self._sample_tools(), self._NON_REASONING_MODEL, None
            )
            is None
        )

    def test_skips_reasoning_for_watsonx_gpt_oss_with_tools(self) -> None:
        """Harmony on WatsonX does not accept reasoning_effort none with tools."""
        assert (
            apply_reasoning_for_resolved_tools(
                None,
                self._sample_tools(),
                "watsonx/openai/gpt-oss-120b",
                None,
            )
            is None
        )

    def test_skips_reasoning_for_opt_in_model_with_tools(self) -> None:
        """Do not inject reasoning for opt-in models that default to off."""
        assert (
            apply_reasoning_for_resolved_tools(
                None, self._sample_tools(), self._OPT_IN_MODEL, None
            )
            is None
        )

    def test_preserves_reasoning_when_model_cannot_disable_it(self) -> None:
        """Preserve supported reasoning effort when tools are present on o3."""
        reasoning = OpenAIResponseReasoning(effort="medium")

        assert (
            apply_reasoning_for_resolved_tools(
                reasoning, self._sample_tools(), "openai/o3", None
            )
            == reasoning
        )

    def test_sets_none_effort_when_tools_present_and_reasoning_missing(self) -> None:
        """Default to explicit effort none when tools are present."""
        result = apply_reasoning_for_resolved_tools(
            None, self._sample_tools(), self._DEFAULT_ON_MODEL, None
        )
        assert result is not None
        assert result.effort == "none"

    def test_forces_none_effort_when_tools_present_and_reasoning_requested(
        self,
    ) -> None:
        """Override non-none reasoning effort when tools are present."""
        reasoning = OpenAIResponseReasoning(effort="medium")
        result = apply_reasoning_for_resolved_tools(
            reasoning, self._sample_tools(), self._DEFAULT_ON_MODEL, None
        )
        assert result is not None
        assert result.effort == "none"

    def test_keeps_none_effort_when_tools_present(self) -> None:
        """Preserve other reasoning fields when forcing effort to none."""
        reasoning = OpenAIResponseReasoning(effort="none", summary="concise")
        result = apply_reasoning_for_resolved_tools(
            reasoning, self._sample_tools(), self._DEFAULT_ON_MODEL, None
        )
        assert result is not None
        assert result is not reasoning
        assert result.effort == "none"
        assert result.summary == "concise"

    def test_sets_none_effort_when_skills_configured_without_resolved_tools(
        self,
    ) -> None:
        """Skills configuration counts as tool-bearing for reasoning-default models."""
        skills = SkillsConfiguration(paths=[Path("/app-root/skills/echo")])
        result = apply_reasoning_for_resolved_tools(
            None,
            None,
            "openai/gpt-5.6-luna",
            skills,
        )
        assert result is not None
        assert result.effort == "none"

    def test_skips_reasoning_for_skills_on_non_reasoning_model(self) -> None:
        """Skills configuration alone does not affect non-reasoning models."""
        skills = SkillsConfiguration(paths=[Path("/app-root/skills/echo")])
        assert (
            apply_reasoning_for_resolved_tools(
                None,
                None,
                self._NON_REASONING_MODEL,
                skills,
            )
            is None
        )

    def test_sets_none_effort_when_skills_configuration_object_has_empty_paths(
        self,
    ) -> None:
        """Any non-None skills configuration object triggers the tools path."""
        skills = SkillsConfiguration()
        result = apply_reasoning_for_resolved_tools(
            None,
            None,
            self._DEFAULT_ON_MODEL,
            skills,
        )
        assert result is not None
        assert result.effort == "none"


class TestResolveToolChoice:
    """Tests for resolve_tool_choice (ToolChoiceMode, AllowedTools, explicit/implicit tools)."""

    @staticmethod
    def _passthrough_translate(mocker: MockerFixture) -> None:
        mocker.patch(
            "utils.responses.translate_tools_vector_store_ids",
            side_effect=lambda t, _: t,
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "tools_arg",
        [
            cast(
                "list[InputTool]",
                [InputToolFileSearch(vector_store_ids=["vs1"])],
            ),
            None,
        ],
    )
    async def test_tool_choice_none_returns_none_tuple(
        self, mocker: MockerFixture, tools_arg: Optional[list[InputTool]]
    ) -> None:
        """ToolChoiceMode.none always yields (None, None)."""
        mocker.patch("utils.responses.prepare_tools", new_callable=mocker.AsyncMock)
        out = await resolve_tool_choice(
            tools_arg,
            ToolChoiceMode.none,
            "token",
        )
        assert out == (None, None)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("choice", "expected_choice"),
        [
            (ToolChoiceMode.auto, ToolChoiceMode.auto),
            (None, ToolChoiceMode.auto),
        ],
    )
    async def test_explicit_tools_auto_or_default_auto(
        self,
        mocker: MockerFixture,
        choice: Optional[ToolChoiceMode],
        expected_choice: ToolChoiceMode,
    ) -> None:
        """Explicit tools with auto or omitted tool_choice pass through."""
        self._passthrough_translate(mocker)
        tools = cast(
            "list[InputTool]",
            [InputToolFileSearch(vector_store_ids=["vs1"])],
        )
        prepared, resolved_choice = await resolve_tool_choice(
            tools,
            choice,
            "token",
        )
        assert prepared is not None
        assert prepared[0].type == "file_search"
        assert resolved_choice == expected_choice

    @pytest.mark.asyncio
    async def test_explicit_tools_tool_choice_required(
        self, mocker: MockerFixture
    ) -> None:
        """Explicit tools with ToolChoiceMode.required are preserved."""
        self._passthrough_translate(mocker)
        tools = cast(
            "list[InputTool]",
            [InputToolFileSearch(vector_store_ids=["vs1"])],
        )
        prepared, choice = await resolve_tool_choice(
            tools,
            ToolChoiceMode.required,
            "token",
        )
        assert prepared is not None
        assert choice == ToolChoiceMode.required

    @pytest.mark.asyncio
    async def test_tool_choice_object_explicit_tools_pass_through(
        self, mocker: MockerFixture
    ) -> None:
        """Object-shaped tool_choice passes through with prepared tools when tools are provided."""
        self._passthrough_translate(mocker)
        tool_choice_obj = ToolChoiceFileSearch()
        tools = cast(
            "list[InputTool]",
            [InputToolFileSearch(vector_store_ids=["vs1"])],
        )
        prepared, choice = await resolve_tool_choice(
            tools,
            tool_choice_obj,
            "token",
        )
        assert prepared == tools
        assert choice is tool_choice_obj

    @pytest.mark.asyncio
    async def test_tool_choice_object_implicit_prepare_empty_returns_none_tuple(
        self, mocker: MockerFixture
    ) -> None:
        """Object-shaped tool_choice is cleared when no tools are prepared."""
        mocker.patch(
            "utils.responses.prepare_tools",
            new_callable=mocker.AsyncMock,
            return_value=None,
        )
        tool_choice_obj = ToolChoiceFileSearch()
        prepared, choice = await resolve_tool_choice(
            None,
            tool_choice_obj,
            "token",
        )
        assert (prepared, choice) == (None, None)

    @pytest.mark.asyncio
    async def test_allowed_tools_required_filters_explicit_to_file_search(
        self, mocker: MockerFixture
    ) -> None:
        """AllowedTools mode=required filters to allowlist."""
        self._passthrough_translate(mocker)
        allowed = OpenAIResponseInputToolChoiceAllowedTools(
            mode="required",
            tools=[{"type": "file_search"}],
        )
        tools = cast(
            "list[InputTool]",
            [
                InputToolFileSearch(vector_store_ids=["vs1"]),
                InputToolMCP(server_label="s1", server_url="http://example.com"),
            ],
        )
        prepared, choice = await resolve_tool_choice(tools, allowed, "token")
        assert prepared is not None
        assert len(prepared) == 1
        assert prepared[0].type == "file_search"
        assert choice == ToolChoiceMode.required

    @pytest.mark.asyncio
    async def test_allowed_tools_auto_explicit_same_filter(
        self, mocker: MockerFixture
    ) -> None:
        """AllowedTools mode=auto maps to ToolChoiceMode.auto after filtering."""
        self._passthrough_translate(mocker)
        allowed = OpenAIResponseInputToolChoiceAllowedTools(
            mode="auto",
            tools=[{"type": "mcp", "server_label": "keep"}],
        )
        tools = cast(
            "list[InputTool]",
            [
                InputToolMCP(server_label="keep", server_url="http://a"),
                InputToolMCP(server_label="drop", server_url="http://b"),
            ],
        )
        prepared, choice = await resolve_tool_choice(tools, allowed, "token")
        assert prepared is not None
        assert len(prepared) == 1
        assert prepared[0].type == "mcp"
        assert prepared[0].server_label == "keep"
        assert choice == ToolChoiceMode.auto

    @pytest.mark.asyncio
    async def test_allowed_tools_no_match_returns_none_tuple(
        self, mocker: MockerFixture
    ) -> None:
        """When allowlist excludes all tools, return (None, None)."""
        self._passthrough_translate(mocker)
        allowed = OpenAIResponseInputToolChoiceAllowedTools(
            mode="auto",
            tools=[{"type": "mcp", "server_label": "other"}],
        )
        tools = cast(
            "list[InputTool]",
            [InputToolFileSearch(vector_store_ids=["vs1"])],
        )
        assert await resolve_tool_choice(tools, allowed, "token") == (None, None)

    @pytest.mark.asyncio
    async def test_allowed_tools_function_tool_filtered_by_type_and_name(
        self, mocker: MockerFixture
    ) -> None:
        """Allowlist can target function tools by type and name."""
        self._passthrough_translate(mocker)
        allowed = OpenAIResponseInputToolChoiceAllowedTools(
            mode="required",
            tools=[{"type": "function", "name": "keep_fn"}],
        )
        tools = cast(
            "list[InputTool]",
            [
                InputToolFunction(name="keep_fn", parameters={}),
                InputToolFunction(name="drop_fn", parameters={}),
            ],
        )
        prepared, choice = await resolve_tool_choice(tools, allowed, "token")
        assert prepared is not None
        assert len(prepared) == 1
        assert isinstance(prepared[0], InputToolFunction)
        assert prepared[0].name == "keep_fn"
        assert choice == ToolChoiceMode.required

    @pytest.mark.asyncio
    async def test_allowed_tools_web_search_must_match_type_literal(
        self, mocker: MockerFixture
    ) -> None:
        """Web search variants only match if allowlist type matches tool.type exactly."""
        self._passthrough_translate(mocker)
        allowed = OpenAIResponseInputToolChoiceAllowedTools(
            mode="auto",
            tools=[{"type": "web_search"}],
        )
        tools = cast(
            "list[InputTool]",
            [
                InputToolWebSearch(type="web_search"),
                InputToolWebSearch(type="web_search_preview"),
            ],
        )
        prepared, choice = await resolve_tool_choice(tools, allowed, "token")
        assert prepared is not None
        assert len(prepared) == 1
        assert prepared[0].type == "web_search"
        assert choice == ToolChoiceMode.auto

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "mode_choice",
        [ToolChoiceMode.auto, ToolChoiceMode.required],
    )
    async def test_implicit_tool_choice_uses_prepare_tools(
        self, mocker: MockerFixture, mode_choice: ToolChoiceMode
    ) -> None:
        """No explicit tools: prepared list and mode follow tool_choice when tools exist."""
        fs = InputToolFileSearch(vector_store_ids=["vs1"])
        mocker.patch(
            "utils.responses.prepare_tools",
            new_callable=mocker.AsyncMock,
            return_value=[fs],
        )
        prepared, choice = await resolve_tool_choice(
            None,
            mode_choice,
            "token",
        )
        assert prepared == [fs]
        assert choice == mode_choice

    @pytest.mark.asyncio
    async def test_implicit_prepare_tools_returns_none_clears_tool_choice(
        self, mocker: MockerFixture
    ) -> None:
        """When prepare_tools returns None, tool_choice is cleared."""
        mocker.patch(
            "utils.responses.prepare_tools",
            new_callable=mocker.AsyncMock,
            return_value=None,
        )
        prepared, choice = await resolve_tool_choice(
            None,
            ToolChoiceMode.auto,
            "token",
        )
        assert prepared is None
        assert choice is None

    @pytest.mark.asyncio
    async def test_allowed_tools_applies_after_prepare_tools(
        self, mocker: MockerFixture
    ) -> None:
        """No explicit tools: AllowedTools filters prepare_tools output."""
        fs = InputToolFileSearch(vector_store_ids=["vs1"])
        mcp = InputToolMCP(server_label="s1", server_url="http://x")
        mocker.patch(
            "utils.responses.prepare_tools",
            new_callable=mocker.AsyncMock,
            return_value=[fs, mcp],
        )
        allowed = OpenAIResponseInputToolChoiceAllowedTools(
            mode="auto",
            tools=[{"type": "mcp", "server_label": "s1"}],
        )
        prepared, choice = await resolve_tool_choice(
            None,
            allowed,
            "token",
        )
        assert prepared is not None
        assert len(prepared) == 1
        assert prepared[0].type == "mcp"
        assert choice == ToolChoiceMode.auto

    @pytest.mark.asyncio
    async def test_allowed_tools_implicit_filter_excludes_all_tools(
        self, mocker: MockerFixture
    ) -> None:
        """Implicit tools: allowlist can remove every prepared tool."""
        mcp = InputToolMCP(server_label="s1", server_url="http://x")
        mocker.patch(
            "utils.responses.prepare_tools",
            new_callable=mocker.AsyncMock,
            return_value=[mcp],
        )
        allowed = OpenAIResponseInputToolChoiceAllowedTools(
            mode="auto",
            tools=[{"type": "file_search"}],
        )
        prepared, choice = await resolve_tool_choice(None, allowed, "token")
        assert prepared is None
        assert choice is None

    @pytest.mark.asyncio
    async def test_allowed_tools_implicit_required_mode_after_prepare(
        self, mocker: MockerFixture
    ) -> None:
        """AllowedTools with mode=required after implicit prepare_tools."""
        mcp = InputToolMCP(server_label="s1", server_url="http://x")
        mocker.patch(
            "utils.responses.prepare_tools",
            new_callable=mocker.AsyncMock,
            return_value=[mcp],
        )
        allowed = OpenAIResponseInputToolChoiceAllowedTools(
            mode="required",
            tools=[{"type": "mcp"}],
        )
        prepared, choice = await resolve_tool_choice(None, allowed, "token")
        assert prepared == [mcp]
        assert choice == ToolChoiceMode.required


class TestFilterToolsByAllowedEntries:
    """Tests for filter_tools_by_allowed_entries (per-type matching)."""

    def test_none_tools_returns_none(self) -> None:
        """None tools yields None."""
        assert filter_tools_by_allowed_entries(None, [{"type": "file_search"}]) is None

    def test_file_search_type_only_keeps_all_file_search(self) -> None:
        """One entry ``{type: file_search}`` keeps every file_search tool."""
        tools = cast(
            "list[InputTool]",
            [
                InputToolFileSearch(vector_store_ids=["a"]),
                InputToolFileSearch(vector_store_ids=["b"]),
            ],
        )
        out = filter_tools_by_allowed_entries(tools, [{"type": "file_search"}])
        assert out is not None
        assert len(out) == 2

    def test_empty_allowlist_keeps_nothing(self) -> None:
        """Empty allowlist removes every tool."""
        tools = cast(
            "list[InputTool]",
            [InputToolFileSearch(vector_store_ids=["a"])],
        )
        assert not filter_tools_by_allowed_entries(tools, [])

    def test_mcp_type_only_matches_all_mcp_tools(self) -> None:
        """``{type: mcp}`` keeps every MCP tool regardless of server_label."""
        tools = cast(
            "list[InputTool]",
            [
                InputToolMCP(server_label="a", server_url="http://a"),
                InputToolMCP(server_label="b", server_url="http://b"),
            ],
        )
        out = filter_tools_by_allowed_entries(tools, [{"type": "mcp"}])
        assert out is not None
        assert len(out) == 2

    def test_mcp_type_and_server_label_specific(self) -> None:
        """Restrict to one MCP server using type + server_label."""
        tools = cast(
            "list[InputTool]",
            [
                InputToolMCP(server_label="keep", server_url="http://a"),
                InputToolMCP(server_label="other", server_url="http://b"),
            ],
        )
        out = filter_tools_by_allowed_entries(
            tools,
            [{"type": "mcp", "server_label": "keep"}],
        )
        assert out is not None
        assert len(out) == 1
        assert isinstance(out[0], InputToolMCP)
        assert out[0].server_label == "keep"

    def test_function_type_and_name(self) -> None:
        """Function tools match on type and name."""
        tools = cast(
            "list[InputTool]",
            [
                InputToolFunction(name="fn_a", parameters={}),
                InputToolFunction(name="fn_b", parameters={}),
            ],
        )
        out = filter_tools_by_allowed_entries(
            tools,
            [{"type": "function", "name": "fn_b"}],
        )
        assert out is not None
        assert len(out) == 1
        assert isinstance(out[0], InputToolFunction)
        assert out[0].name == "fn_b"

    def test_web_search_type_literal_must_match(self) -> None:
        """web_search vs web_search_preview require distinct allowlist entries."""
        tools = cast(
            "list[InputTool]",
            [
                InputToolWebSearch(type="web_search"),
                InputToolWebSearch(type="web_search_preview"),
            ],
        )
        out = filter_tools_by_allowed_entries(
            tools,
            [{"type": "web_search_preview"}],
        )
        assert out is not None
        assert len(out) == 1
        assert out[0].type == "web_search_preview"

    def test_multiple_allowlist_entries_or_semantics(self) -> None:
        """A tool is kept if it matches any allowlist entry."""
        tools = cast(
            "list[InputTool]",
            [
                InputToolFileSearch(vector_store_ids=["x"]),
                InputToolMCP(server_label="m", server_url="http://m"),
            ],
        )
        out = filter_tools_by_allowed_entries(
            tools,
            [
                {"type": "function", "name": "nope"},
                {"type": "mcp", "server_label": "m"},
            ],
        )
        assert out is not None
        assert len(out) == 1
        assert out[0].type == "mcp"

    def test_no_entry_matches_returns_empty(self) -> None:
        """When no tool satisfies any entry, result is empty."""
        tools = cast(
            "list[InputTool]",
            [InputToolFileSearch(vector_store_ids=["a"])],
        )
        assert not filter_tools_by_allowed_entries(
            tools,
            [{"type": "mcp", "server_label": "only"}],
        )

    def test_mcp_name_grouped_by_server_narrows_allowed_tools(self) -> None:
        """MCP ``name`` is grouped by ``server_label`` and applied after generic match."""
        tools = cast(
            "list[InputTool]",
            [
                InputToolMCP(
                    server_label="keep",
                    server_url="http://a",
                    allowed_tools=["alpha", "beta"],
                ),
            ],
        )
        out = filter_tools_by_allowed_entries(
            tools,
            [{"type": "mcp", "server_label": "keep", "name": "alpha"}],
        )
        assert out is not None
        assert len(out) == 1
        assert isinstance(out[0], InputToolMCP)
        assert out[0].allowed_tools == ["alpha"]

    def test_mcp_allowed_tools_none_projects_to_entry_names(self) -> None:
        """``allowed_tools`` None permits any name; projection narrows to grouped names."""
        tools = cast(
            "list[InputTool]",
            [
                InputToolMCP(
                    server_label="s",
                    server_url="http://a",
                    allowed_tools=None,
                ),
            ],
        )
        out = filter_tools_by_allowed_entries(
            tools,
            [{"type": "mcp", "server_label": "s", "name": "gamma"}],
        )
        assert out is not None
        assert len(out) == 1
        assert isinstance(out[0], InputToolMCP)
        assert out[0].allowed_tools == ["gamma"]

    @pytest.mark.parametrize("unrestricted_first", [True, False])
    def test_mcp_server_without_name_in_allowlist_skips_projection(
        self, unrestricted_first: bool
    ) -> None:
        """Any MCP entry without ``name`` for that server disables name narrowing."""
        tools = cast(
            "list[InputTool]",
            [
                InputToolMCP(
                    server_label="s",
                    server_url="http://a",
                    allowed_tools=["a", "b"],
                ),
            ],
        )
        allowed_entries = [
            {"type": "mcp", "server_label": "s"},
            {"type": "mcp", "server_label": "s", "name": "a"},
        ]
        if not unrestricted_first:
            allowed_entries.reverse()
        out = filter_tools_by_allowed_entries(tools, allowed_entries)
        assert out is not None
        assert len(out) == 1
        assert isinstance(out[0], InputToolMCP)
        assert out[0].allowed_tools == ["a", "b"]

    def test_mcp_allowed_tools_filter_tool_names_none(self) -> None:
        """AllowedToolsFilter with ``tool_names`` None does not block grouped names."""
        tools = cast(
            "list[InputTool]",
            [
                InputToolMCP(
                    server_label="s",
                    server_url="http://a",
                    allowed_tools=AllowedToolsFilter(tool_names=None),
                ),
            ],
        )
        out = filter_tools_by_allowed_entries(
            tools,
            [{"type": "mcp", "server_label": "s", "name": "z"}],
        )
        assert out is not None
        assert len(out) == 1
        assert isinstance(out[0], InputToolMCP)
        assert out[0].allowed_tools == ["z"]

    def test_mcp_allowed_tools_filter_intersects_with_grouped_names(self) -> None:
        """AllowedToolsFilter with explicit ``tool_names`` intersects grouped allowlist names."""
        tools = cast(
            "list[InputTool]",
            [
                InputToolMCP(
                    server_label="s",
                    server_url="http://a",
                    allowed_tools=AllowedToolsFilter(tool_names=["alpha", "beta"]),
                ),
            ],
        )
        out = filter_tools_by_allowed_entries(
            tools,
            [{"type": "mcp", "server_label": "s", "name": "alpha"}],
        )
        assert out is not None
        assert len(out) == 1
        assert isinstance(out[0], InputToolMCP)
        assert out[0].allowed_tools == ["alpha"]

    def test_mcp_name_not_permitted_drops_tool(self) -> None:
        """Empty intersection between grouped names and ``allowed_tools`` drops the tool."""
        tools = cast(
            "list[InputTool]",
            [
                InputToolMCP(
                    server_label="s",
                    server_url="http://a",
                    allowed_tools=["only_this"],
                ),
            ],
        )
        assert not filter_tools_by_allowed_entries(
            tools,
            [{"type": "mcp", "server_label": "s", "name": "other"}],
        )


class TestPrepareTools:
    """Tests for prepare_tools function."""

    @pytest.mark.asyncio
    async def test_prepare_tools_with_vector_store_ids(
        self, mocker: MockerFixture
    ) -> None:
        """Test prepare_tools with specified vector store IDs."""
        mocker.patch("utils.responses.get_mcp_tools", return_value=None)

        result = await prepare_tools(["vs1", "vs2"], False, "token")
        assert result is not None
        assert len(result) == 1
        assert result[0].type == "file_search"
        assert result[0].vector_store_ids == ["vs1", "vs2"]

    @pytest.mark.asyncio
    async def test_prepare_tools_with_mcp_servers(self, mocker: MockerFixture) -> None:
        """Test prepare_tools includes MCP tools."""
        mock_mcp_tool = InputToolMCP(
            server_label="test-server",
            server_url="http://test",
        )
        mocker.patch("utils.responses.get_mcp_tools", return_value=[mock_mcp_tool])

        result = await prepare_tools(["vs1"], False, "token")
        assert result is not None
        assert len(result) == 2  # RAG tool + MCP tool
        assert any(tool.type == "mcp" for tool in result)

    @pytest.mark.asyncio
    async def test_prepare_tools_empty_toolgroups(self, mocker: MockerFixture) -> None:
        """Test prepare_tools returns None when no tools are available."""
        mocker.patch("utils.responses.get_mcp_tools", return_value=None)

        result = await prepare_tools(None, False, "token")
        assert result is None

    @pytest.mark.asyncio
    async def test_prepare_tools_no_tools_true(self) -> None:
        """Test prepare_tools returns None when no_tools=True."""
        # Should return None immediately without fetching vector stores or MCP tools
        result = await prepare_tools(["vs1", "vs2"], True, "token")

        assert result is None


class TestResolveVectorStoreIds:
    """Tests for resolve_vector_store_ids function."""

    @staticmethod
    def _make_byok_rag(rag_id: str, vector_db_id: str) -> RagStore:
        """Create a RagStore instance for testing."""
        return RagStore(
            rag_id=rag_id,
            vector_db_id=vector_db_id,
            db_path="tests/configuration/rag.txt",
            backend="faiss",
            embedding_model="model",
            embedding_dimension=768,
            score_multiplier=1.0,
        )

    def test_translates_customer_facing_ids_to_internal(self) -> None:
        """Test that customer-facing rag_ids are translated to vector_db_ids."""
        byok_rags = [
            self._make_byok_rag("ocp_docs", "vs-001"),
            self._make_byok_rag("knowledge_base", "vs-002"),
        ]
        result = resolve_vector_store_ids(["ocp_docs", "knowledge_base"], byok_rags)
        assert result == ["vs-001", "vs-002"]

    def test_passes_through_unknown_ids(self) -> None:
        """Test that IDs not matching any rag_id are passed through unchanged."""
        byok_rags = [self._make_byok_rag("ocp_docs", "vs-001")]
        result = resolve_vector_store_ids(["unknown-id"], byok_rags)
        assert result == ["unknown-id"]

    def test_mixed_known_and_unknown_ids(self) -> None:
        """Test mix of customer-facing IDs and raw OGX IDs."""
        byok_rags = [self._make_byok_rag("ocp_docs", "vs-001")]
        result = resolve_vector_store_ids(["ocp_docs", "already-internal"], byok_rags)
        assert result == ["vs-001", "already-internal"]

    def test_empty_vector_store_ids(self) -> None:
        """Test that empty input returns empty output."""
        byok_rags = [self._make_byok_rag("ocp_docs", "vs-001")]
        result = resolve_vector_store_ids([], byok_rags)
        assert result == []

    def test_empty_byok_rags(self) -> None:
        """Test that all IDs pass through when no BYOK RAGs are configured."""
        result = resolve_vector_store_ids(["vs-001", "vs-002"], [])
        assert result == ["vs-001", "vs-002"]

    def test_preserves_order(self) -> None:
        """Test that output order matches input order."""
        byok_rags = [
            self._make_byok_rag("b_rag", "vs-b"),
            self._make_byok_rag("a_rag", "vs-a"),
        ]
        result = resolve_vector_store_ids(["a_rag", "b_rag"], byok_rags)
        assert result == ["vs-a", "vs-b"]


class TestPrepareToolsTranslatesVectorStoreIds:
    """Tests that prepare_tools translates BYOK IDs before building RAG tools."""

    @pytest.mark.asyncio
    async def test_translates_byok_ids_in_prepare_tools(
        self, mocker: MockerFixture
    ) -> None:
        """Test that prepare_tools translates customer-facing IDs to internal IDs."""
        mocker.patch("utils.responses.get_mcp_tools", return_value=None)

        # Configure BYOK RAG mapping
        mock_byok_rag = mocker.Mock()
        mock_byok_rag.rag_id = "ocp_docs"
        mock_byok_rag.vector_db_id = "vs-001"
        mock_config = mocker.Mock()
        mock_config.configuration.rag.byok.stores = [mock_byok_rag]
        mock_config.configuration.rag.retrieval.tool.sources = []
        mock_config.rag.retrieval.tool.max_chunks = (
            constants.DEFAULT_TOOL_RAG_MAX_CHUNKS
        )
        mock_config.configuration.rag.retrieval.inline.sources = []
        mocker.patch("utils.responses.configuration", mock_config)

        result = await prepare_tools(["ocp_docs"], False, "token")
        assert result is not None
        assert len(result) == 1
        assert result[0].type == "file_search"
        assert result[0].vector_store_ids == ["vs-001"]

    @pytest.mark.asyncio
    async def test_passes_through_unknown_ids_in_prepare_tools(
        self, mocker: MockerFixture
    ) -> None:
        """Test that prepare_tools passes through IDs not in BYOK config."""
        mocker.patch("utils.responses.get_mcp_tools", return_value=None)

        # Configure empty BYOK RAG
        mock_config = mocker.Mock()
        mock_config.configuration.rag.byok.stores = []
        mock_config.configuration.rag.retrieval.tool.sources = []
        mock_config.rag.retrieval.tool.max_chunks = (
            constants.DEFAULT_TOOL_RAG_MAX_CHUNKS
        )
        mock_config.configuration.rag.retrieval.inline.sources = []
        mocker.patch("utils.responses.configuration", mock_config)

        result = await prepare_tools(["raw-internal-id"], False, "token")
        assert result is not None
        assert isinstance(result[0], InputToolFileSearch)
        assert result[0].vector_store_ids == ["raw-internal-id"]


class TestPrepareToolsVectorStoreResolution:
    """Tests for vector store ID resolution priority in prepare_tools."""

    @pytest.mark.asyncio
    async def test_uses_rag_tool_config_when_no_per_request_ids(
        self, mocker: MockerFixture
    ) -> None:
        """Test that rag.tool config IDs are used when no per-request IDs are provided."""
        mocker.patch("utils.responses.get_mcp_tools", return_value=None)

        mock_config = mocker.Mock()
        mock_config.configuration.rag.byok.stores = []
        mock_config.configuration.rag.retrieval.tool.sources = [
            "rag-tool-id-1",
            "rag-tool-id-2",
        ]
        mock_config.rag.retrieval.tool.max_chunks = (
            constants.DEFAULT_TOOL_RAG_MAX_CHUNKS
        )
        mock_config.configuration.rag.retrieval.inline.sources = []
        mocker.patch("utils.responses.configuration", mock_config)

        result = await prepare_tools(None, False, "token")

        assert result is not None
        assert len(result) == 1
        assert result[0].type == "file_search"
        assert result[0].vector_store_ids == ["rag-tool-id-1", "rag-tool-id-2"]

    @pytest.mark.asyncio
    async def test_rag_tool_config_ids_are_translated(
        self, mocker: MockerFixture
    ) -> None:
        """Test that rag.tool config IDs are translated from rag_ids to vector_db_ids."""
        mocker.patch("utils.responses.get_mcp_tools", return_value=None)

        mock_byok_rag = mocker.Mock()
        mock_byok_rag.rag_id = "ocp_docs"
        mock_byok_rag.vector_db_id = "vs-001"
        mock_config = mocker.Mock()
        mock_config.configuration.rag.byok.stores = [mock_byok_rag]
        mock_config.configuration.rag.retrieval.tool.sources = ["ocp_docs"]
        mock_config.rag.retrieval.tool.max_chunks = (
            constants.DEFAULT_TOOL_RAG_MAX_CHUNKS
        )
        mock_config.configuration.rag.retrieval.inline.sources = []
        mocker.patch("utils.responses.configuration", mock_config)

        result = await prepare_tools(None, False, "token")

        assert result is not None
        assert isinstance(result[0], InputToolFileSearch)
        assert result[0].vector_store_ids == ["vs-001"]

    @pytest.mark.asyncio
    async def test_inline_rag_config_does_not_affect_tool_rag(
        self, mocker: MockerFixture
    ) -> None:
        """Test that configuring rag.inline have no effect on tool rag."""
        mocker.patch("utils.responses.get_mcp_tools", return_value=None)

        mock_config = mocker.Mock()
        mock_config.configuration.rag.byok.stores = []
        mock_config.configuration.rag.retrieval.tool.sources = []
        mock_config.configuration.rag.retrieval.inline.sources = [
            "inline-store-id"
        ]  # inline is configured
        mocker.patch("utils.responses.configuration", mock_config)

        result = await prepare_tools(None, False, "token")

        assert result is None

    @pytest.mark.asyncio
    async def test_per_request_ids_override_rag_tool_config(
        self, mocker: MockerFixture
    ) -> None:
        """Test that per-request vector_store_ids take priority over rag.tool config."""
        mocker.patch("utils.responses.get_mcp_tools", return_value=None)

        mock_config = mocker.Mock()
        mock_config.configuration.rag.byok.stores = []
        mock_config.configuration.rag.retrieval.tool.sources = ["config-id-1"]
        mock_config.rag.retrieval.tool.max_chunks = (
            constants.DEFAULT_TOOL_RAG_MAX_CHUNKS
        )
        mock_config.configuration.rag.retrieval.inline.sources = []
        mocker.patch("utils.responses.configuration", mock_config)

        result = await prepare_tools(["request-id-1"], False, "token")

        assert result is not None
        assert isinstance(result[0], InputToolFileSearch)
        assert result[0].vector_store_ids == ["request-id-1"]

    @pytest.mark.asyncio
    async def test_tool_rag_disabled_when_tool_not_configured(
        self, mocker: MockerFixture
    ) -> None:
        """Test no rag tools is returned when rag.tool is not set and there is no per-request vector ids."""
        mocker.patch("utils.responses.get_mcp_tools", return_value=None)

        mock_config = mocker.Mock()
        mock_config.configuration.rag.byok.stores = []
        mock_config.configuration.rag.retrieval.tool.sources = []
        mock_config.rag.retrieval.tool.max_chunks = (
            constants.DEFAULT_TOOL_RAG_MAX_CHUNKS
        )
        mock_config.configuration.rag.retrieval.inline.sources = []
        mocker.patch("utils.responses.configuration", mock_config)

        result = await prepare_tools(None, False, "token")

        assert result is None


class TestModelSelection:
    """Tests for model selection and availability checks."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("request_model", "last_provider", "expected"),
        [
            ("request/model", "previous", "request/model"),
            (None, "previous", "previous/model"),
            (None, "", "default/model"),
        ],
    )
    async def test_selection_precedence(
        self,
        request_model: str | None,
        last_provider: str,
        expected: str,
        mocker: MockerFixture,
    ) -> None:
        """Prefer the requested model, then complete history, then the default."""
        client = mock_async_ogx_client(mocker)
        mocker.patch(
            "utils.responses.configuration",
            mocker.Mock(
                inference=InferenceConfiguration(
                    default_provider="default", default_model="model"
                )
            ),
        )
        conversation = UserConversation(
            last_used_model="model", last_used_provider=last_provider
        )

        assert (
            await select_model_for_responses(request_model, client, conversation)
            == expected
        )
        client.openai.list.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_selects_watsonx_resource_id(self, mocker: MockerFixture) -> None:
        """Skip embeddings and use the first LLM's Watsonx resource ID."""
        client = mock_async_ogx_client(mocker)
        client.openai.list.return_value = make_openai_models_list_response(
            make_openai_model(model_id="provider/embedding", model_type="embedding"),
            make_openai_model(
                model_id="openai/gpt-oss-120b",
                provider_id="watsonx",
                provider_resource_id="watsonx/openai/gpt-oss-120b",
            ),
            make_openai_model(model_id="provider/second-llm"),
        )
        mocker.patch("utils.responses.configuration", mocker.Mock(inference=None))

        assert (
            await select_model_for_responses(None, client, None)
            == "watsonx/openai/gpt-oss-120b"
        )

    @pytest.mark.asyncio
    async def test_no_llm_available(self, mocker: MockerFixture) -> None:
        """Return a 404 when the catalog contains only embedding models."""
        client = mock_async_ogx_client(mocker)
        client.openai.list.return_value = make_openai_models_list_response(
            make_openai_model(model_type="embedding")
        )
        mocker.patch("utils.responses.configuration", mocker.Mock(inference=None))

        with pytest.raises(HTTPException) as exc_info:
            await select_model_for_responses(None, client, None)

        assert exc_info.value.status_code == 404

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("model_id", "available"),
        [("watsonx/openai/gpt-oss-120b", True), ("watsonx/openai/other", False)],
    )
    async def test_checks_watsonx_catalog_id(
        self, model_id: str, available: bool, mocker: MockerFixture
    ) -> None:
        """Match the full model name even if OGX omits the Watsonx prefix."""
        client = mock_async_ogx_client(mocker)
        client.openai.list.return_value = make_openai_models_list_response(
            make_openai_model(model_id="openai/gpt-oss-120b", provider_id="watsonx")
        )

        assert await check_model_configured(client, model_id) is available

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("backend_status", "http_status"), [(None, 503), (400, 500)]
    )
    async def test_translates_catalog_errors(
        self, backend_status: int | None, http_status: int, mocker: MockerFixture
    ) -> None:
        """Distinguish an unavailable backend from a catalog API error."""
        client = mock_async_ogx_client(mocker)
        client.openai.list.side_effect = ApiException(status=backend_status)

        with pytest.raises(HTTPException) as exc_info:
            await check_model_configured(client, "provider/model")

        assert exc_info.value.status_code == http_status


class TestPrepareResponsesParams:
    """Tests for prepare_responses_params function."""

    @pytest.mark.asyncio
    async def test_requested_model_missing_from_catalog(
        self, mocker: MockerFixture
    ) -> None:
        """Reject an unknown requested model before creating a conversation."""
        client = mock_async_ogx_client(mocker)
        client.openai.list.return_value = make_openai_models_list_response(
            make_openai_model()
        )
        request = QueryRequest.model_validate(
            {"query": "test", "provider": "provider", "model": "missing"}
        )

        with pytest.raises(HTTPException) as exc_info:
            await prepare_responses_params(client, request, None, "token")

        assert exc_info.value.status_code == 404
        client.conversations.create.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_prepare_responses_params_with_conversation_id(
        self, mocker: MockerFixture
    ) -> None:
        """Test prepare_responses_params with existing conversation ID."""
        mock_client = mock_async_ogx_client(mocker)
        mock_client.openai.list = mocker.AsyncMock(
            return_value=make_openai_models_list_response(
                make_openai_model(
                    model_id="provider1/model1",
                    provider_id="provider1",
                    model_type="llm",
                )
            )
        )

        query_request = QueryRequest(
            query="test", conversation_id="123e4567-e89b-12d3-a456-426614174000"
        )  # pyright: ignore[reportCallIssue]

        mock_config = mocker.Mock()
        mock_config.inference = InferenceConfiguration()
        mocker.patch("utils.responses.configuration", mock_config)
        mocker.patch("utils.responses.get_system_prompt", return_value="System prompt")
        mocker.patch("utils.responses.prepare_tools", return_value=None)
        mocker.patch("utils.responses.prepare_input", return_value="test")

        result = await prepare_responses_params(
            mock_client, query_request, None, "token"
        )
        assert result.input == "test"
        assert result.model == "provider1/model1"
        assert result.conversation == "123e4567-e89b-12d3-a456-426614174000"

    @pytest.mark.asyncio
    async def test_prepare_responses_params_create_conversation(
        self, mocker: MockerFixture
    ) -> None:
        """Test prepare_responses_params creates new conversation when ID not provided."""
        mock_client = mock_async_ogx_client(mocker)
        mock_client.openai.list = mocker.AsyncMock(
            return_value=make_openai_models_list_response(
                make_openai_model(
                    model_id="provider1/model1",
                    provider_id="provider1",
                    model_type="llm",
                )
            )
        )

        mock_conversation = mocker.Mock()
        mock_conversation.id = "new_conv_id"
        mock_client.conversations.create = mocker.AsyncMock(
            return_value=mock_conversation
        )

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]

        mock_config = mocker.Mock()
        mock_config.inference = InferenceConfiguration()
        mocker.patch("utils.responses.configuration", mock_config)
        mocker.patch("utils.responses.get_system_prompt", return_value="System prompt")
        mocker.patch("utils.responses.prepare_tools", return_value=None)
        mocker.patch("utils.responses.prepare_input", return_value="test")

        result = await prepare_responses_params(
            mock_client, query_request, None, "token"
        )
        assert result.conversation == "new_conv_id"
        mock_client.conversations.create.assert_called_once()

    @pytest.mark.asyncio
    async def test_prepare_responses_params_connection_error_on_models(
        self, mocker: MockerFixture
    ) -> None:
        """Test prepare_responses_params raises HTTPException on connection error when fetching models."""
        mock_client = mock_async_ogx_client(mocker)
        mock_client.openai.list = mocker.AsyncMock(
            side_effect=ApiException(status=None, reason="Connection failed")
        )

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]
        mock_config = mocker.Mock()
        mock_config.inference = InferenceConfiguration()
        mocker.patch("utils.responses.configuration", mock_config)

        with pytest.raises(HTTPException) as exc_info:
            await prepare_responses_params(mock_client, query_request, None, "token")
        assert exc_info.value.status_code == 503

    @pytest.mark.asyncio
    async def test_prepare_responses_params_connection_error_on_conversation(
        self, mocker: MockerFixture
    ) -> None:
        """Test prepare_responses_params raises HTTPException on connection error when creating conversation."""
        mock_client = mock_async_ogx_client(mocker)
        mock_client.openai.list = mocker.AsyncMock(
            return_value=make_openai_models_list_response(
                make_openai_model(
                    model_id="provider1/model1",
                    provider_id="provider1",
                    model_type="llm",
                )
            )
        )
        mock_client.conversations.create = mocker.AsyncMock(
            side_effect=ApiException(status=None, reason="Connection failed")
        )

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]

        mock_config = mocker.Mock()
        mock_config.inference = InferenceConfiguration()
        mocker.patch("utils.responses.configuration", mock_config)
        mocker.patch("utils.responses.get_system_prompt", return_value="System prompt")
        mocker.patch("utils.responses.prepare_tools", return_value=None)
        mocker.patch("utils.responses.prepare_input", return_value="test")

        with pytest.raises(HTTPException) as exc_info:
            await prepare_responses_params(mock_client, query_request, None, "token")
        assert exc_info.value.status_code == 503

    @pytest.mark.asyncio
    async def test_prepare_responses_params_api_status_error_on_models(
        self, mocker: MockerFixture
    ) -> None:
        """Test prepare_responses_params raises HTTPException on API status error when fetching models."""
        mock_client = mock_async_ogx_client(mocker)
        mock_client.openai.list = mocker.AsyncMock(
            side_effect=ApiException(status=500, reason="API error")
        )

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]
        mock_config = mocker.Mock()
        mock_config.inference = InferenceConfiguration()
        mocker.patch("utils.responses.configuration", mock_config)

        with pytest.raises(HTTPException) as exc_info:
            await prepare_responses_params(mock_client, query_request, None, "token")
        assert exc_info.value.status_code == 500

    @pytest.mark.asyncio
    async def test_prepare_responses_params_includes_mcp_provider_data_headers(
        self, mocker: MockerFixture
    ) -> None:
        """Test that extra_headers with X-OGX-Provider-Data is set when MCP tools have headers."""
        mock_client = mock_async_ogx_client(mocker)
        mock_client.openai.list = mocker.AsyncMock(
            return_value=make_openai_models_list_response(
                make_openai_model(
                    model_id="provider1/model1",
                    provider_id="provider1",
                    model_type="llm",
                )
            )
        )

        mock_conversation = mocker.Mock()
        mock_conversation.id = "new_conv_id"
        mock_client.conversations.create = mocker.AsyncMock(
            return_value=mock_conversation
        )

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]

        # Simulate MCP tools with headers (as returned by prepare_tools/get_mcp_tools)
        mcp_tools_with_headers = [
            InputToolMCP(
                server_label="mcp::aap-controller",
                server_url="http://aap.foo.redhat.com:8004/sse",
                require_approval="never",
                headers={"X-Authorization": "client-token"},
            ),
            InputToolMCP(
                server_label="mcp::aap-lightspeed",
                server_url="http://aap.foo.redhat.com:8005/sse",
                require_approval="never",
                headers={"X-Authorization": "client-token-2"},
            ),
        ]

        mock_config = mocker.Mock()
        mock_config.inference = InferenceConfiguration()
        mocker.patch("utils.responses.configuration", mock_config)
        mocker.patch("utils.responses.get_system_prompt", return_value="System prompt")
        mocker.patch(
            "utils.responses.prepare_tools", return_value=mcp_tools_with_headers
        )
        mocker.patch("utils.responses.prepare_input", return_value="test")

        result = await prepare_responses_params(
            mock_client, query_request, None, "token"
        )

        # The result should contain extra_headers with X-OGX-Provider-Data
        dumped = result.model_dump()
        assert (
            dumped["extra_headers"] is not None
        ), "extra_headers should not be None when MCP tools have headers"
        assert "X-OGX-Provider-Data" in dumped["extra_headers"]

        provider_data = json.loads(dumped["extra_headers"]["X-OGX-Provider-Data"])
        assert "mcp_headers" in provider_data
        assert provider_data["mcp_headers"] == {
            "http://aap.foo.redhat.com:8004/sse": {"X-Authorization": "client-token"},
            "http://aap.foo.redhat.com:8005/sse": {"X-Authorization": "client-token-2"},
        }

    @pytest.mark.asyncio
    async def test_prepare_responses_params_no_extra_headers_without_mcp_tools(
        self, mocker: MockerFixture
    ) -> None:
        """Test that extra_headers is None when no MCP tools have headers."""
        mock_client = mock_async_ogx_client(mocker)
        mock_client.openai.list = mocker.AsyncMock(
            return_value=make_openai_models_list_response(
                make_openai_model(
                    model_id="provider1/model1",
                    provider_id="provider1",
                    model_type="llm",
                )
            )
        )

        mock_conversation = mocker.Mock()
        mock_conversation.id = "new_conv_id"
        mock_client.conversations.create = mocker.AsyncMock(
            return_value=mock_conversation
        )

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]

        mock_config = mocker.Mock()
        mock_config.inference = InferenceConfiguration()
        mocker.patch("utils.responses.configuration", mock_config)
        mocker.patch("utils.responses.get_system_prompt", return_value="System prompt")
        mocker.patch("utils.responses.prepare_tools", return_value=None)
        mocker.patch("utils.responses.prepare_input", return_value="test")

        result = await prepare_responses_params(
            mock_client, query_request, None, "token"
        )

        dumped = result.model_dump()
        assert dumped.get("extra_headers") is None

    @pytest.mark.asyncio
    async def test_prepare_responses_params_sets_reasoning_none_for_default_on_model_with_tools(
        self, mocker: MockerFixture
    ) -> None:
        """Test query params force reasoning effort none when tools are present."""
        mock_client = mock_async_ogx_client(mocker)
        mock_client.openai.list = mocker.AsyncMock(
            return_value=make_openai_models_list_response(
                make_openai_model(
                    model_id="openai/gpt-5.6-terra",
                    provider_id="openai",
                    model_type="llm",
                )
            )
        )

        mock_conversation = mocker.Mock()
        mock_conversation.id = "new_conv_id"
        mock_client.conversations.create = mocker.AsyncMock(
            return_value=mock_conversation
        )

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]
        tools = cast(
            "list[InputTool]",
            [InputToolFileSearch(vector_store_ids=["vs-1"])],
        )

        mock_config = mocker.Mock()
        mock_config.inference = InferenceConfiguration()
        mocker.patch("utils.responses.configuration", mock_config)
        mocker.patch("utils.responses.get_system_prompt", return_value="System prompt")
        mocker.patch("utils.responses.prepare_tools", return_value=tools)
        mocker.patch("utils.responses.prepare_input", return_value="test")

        result = await prepare_responses_params(
            mock_client, query_request, None, "token"
        )

        assert result.reasoning is not None
        assert result.reasoning.effort == "none"

    @pytest.mark.asyncio
    async def test_prepare_responses_params_sets_reasoning_none_when_skills_configured(
        self, mocker: MockerFixture
    ) -> None:
        """prepare_responses_params forwards configuration.skills into reasoning logic."""
        mock_client = mock_async_ogx_client(mocker)
        mock_client.openai.list = mocker.AsyncMock(
            return_value=make_openai_models_list_response(
                make_openai_model(
                    model_id="openai/gpt-5.6-luna",
                    provider_id="openai",
                    model_type="llm",
                )
            )
        )

        mock_conversation = mocker.Mock()
        mock_conversation.id = "new_conv_id"
        mock_client.conversations.create = mocker.AsyncMock(
            return_value=mock_conversation
        )

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]
        mock_config = mocker.Mock()
        mock_config.inference = InferenceConfiguration()
        mock_config.skills = SkillsConfiguration(paths=[Path("/app-root/skills/echo")])
        mocker.patch("utils.responses.configuration", mock_config)
        mocker.patch("utils.responses.get_system_prompt", return_value="System prompt")
        mocker.patch("utils.responses.prepare_tools", return_value=None)
        mocker.patch("utils.responses.prepare_input", return_value="test")

        result = await prepare_responses_params(
            mock_client, query_request, None, "token"
        )

        assert result.reasoning is not None
        assert result.reasoning.effort == "none"

    @pytest.mark.asyncio
    async def test_prepare_responses_params_omits_reasoning_for_non_reasoning_model(
        self, mocker: MockerFixture
    ) -> None:
        """Test query params do not inject reasoning for non-reasoning models."""
        mock_client = mock_async_ogx_client(mocker)
        mock_client.openai.list = mocker.AsyncMock(
            return_value=make_openai_models_list_response(
                make_openai_model(
                    model_id="openai/gpt-5-chat-latest",
                    provider_id="openai",
                    model_type="llm",
                )
            )
        )

        mock_conversation = mocker.Mock()
        mock_conversation.id = "new_conv_id"
        mock_client.conversations.create = mocker.AsyncMock(
            return_value=mock_conversation
        )

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]
        tools = cast(
            "list[InputTool]",
            [InputToolFileSearch(vector_store_ids=["vs-1"])],
        )

        mock_config = mocker.Mock()
        mock_config.inference = InferenceConfiguration()
        mocker.patch("utils.responses.configuration", mock_config)
        mocker.patch("utils.responses.get_system_prompt", return_value="System prompt")
        mocker.patch("utils.responses.prepare_tools", return_value=tools)
        mocker.patch("utils.responses.prepare_input", return_value="test")

        result = await prepare_responses_params(
            mock_client, query_request, None, "token"
        )

        assert result.reasoning is None

    @pytest.mark.asyncio
    async def test_prepare_responses_params_api_status_error_on_conversation(
        self, mocker: MockerFixture
    ) -> None:
        """Test prepare_responses_params raises HTTPException on API status error when creating conversation."""
        mock_client = mock_async_ogx_client(mocker)
        mock_client.openai.list = mocker.AsyncMock(
            return_value=make_openai_models_list_response(
                make_openai_model(
                    model_id="provider1/model1",
                    provider_id="provider1",
                    model_type="llm",
                )
            )
        )
        mock_client.conversations.create = mocker.AsyncMock(
            side_effect=ApiException(status=500, reason="API error")
        )

        query_request = QueryRequest(query="test")  # pyright: ignore[reportCallIssue]

        mock_config = mocker.Mock()
        mock_config.inference = InferenceConfiguration()
        mocker.patch("utils.responses.configuration", mock_config)
        mocker.patch("utils.responses.get_system_prompt", return_value="System prompt")
        mocker.patch("utils.responses.prepare_tools", return_value=None)
        mocker.patch("utils.responses.prepare_input", return_value="test")

        with pytest.raises(HTTPException) as exc_info:
            await prepare_responses_params(mock_client, query_request, None, "token")
        assert exc_info.value.status_code == 500

    @pytest.mark.asyncio
    async def test_image_attachments_excluded_from_input(
        self, mocker: MockerFixture
    ) -> None:
        """Test that image attachments are excluded from text input."""
        mock_client = mock_async_ogx_client(mocker)
        mock_conversation = mocker.Mock()
        mock_conversation.id = "new_conv_id"
        mock_client.conversations.create = mocker.AsyncMock(
            return_value=mock_conversation
        )

        image_data = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 10).decode()
        text_attachment = Attachment(
            attachment_type="log",
            content="log output",
            content_type="text/plain",
        )
        image_attachment = Attachment(
            attachment_type="image",
            content=image_data,
            content_type="image/jpeg",
        )
        query_request = QueryRequest(
            query="describe this",
            attachments=[text_attachment, image_attachment],
        )  # pyright: ignore[reportCallIssue]

        mock_config = mocker.Mock()
        mock_config.inference = InferenceConfiguration()
        mocker.patch("utils.responses.configuration", mock_config)
        mocker.patch("utils.responses.get_system_prompt", return_value="System prompt")
        mocker.patch("utils.responses.prepare_tools", return_value=None)
        mocker.patch(
            "utils.responses.select_model_for_responses",
            return_value="provider1/model1",
        )
        mocker.patch("utils.responses.check_model_configured", return_value=True)

        result = await prepare_responses_params(
            mock_client, query_request, None, "token"
        )

        assert isinstance(result.input, str)
        assert "log output" in result.input
        assert image_data not in result.input


class TestBuildTurnSummary:
    """Tests for aggregating output from one Responses API turn."""

    def test_missing_response_returns_empty_summary(self) -> None:
        """Return empty fields without recording an LLM call."""
        assert (
            build_turn_summary(None, "provider/model", "/v1/responses") == TurnSummary()
        )

    @pytest.mark.parametrize("filter_server_tools", [True, False])
    def test_collects_output_and_filters_client_tools(
        self, filter_server_tools: bool, mocker: MockerFixture
    ) -> None:
        """Aggregate response text, citations, chunks, tools, and token usage."""
        mocker.patch("utils.responses.recording")
        response = OpenAIResponseObject.model_validate(
            {
                "id": "resp-1",
                "created_at": 0,
                "model": "provider/model",
                "status": "completed",
                "store": False,
                "output": [
                    {
                        "type": "function_call",
                        "call_id": "client-call",
                        "name": "lookup",
                        "arguments": '{"name": "example"}',
                    },
                    {
                        "type": "file_search_call",
                        "id": "search-call",
                        "queries": ["example"],
                        "status": "completed",
                        "results": [
                            {
                                "attributes": {"title": "Guide"},
                                "file_id": "file-1",
                                "filename": "guide.txt",
                                "score": 0.9,
                                "text": "Relevant passage",
                            }
                        ],
                    },
                    {"type": "message", "role": "assistant", "content": "Answer"},
                ],
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 4,
                    "total_tokens": 14,
                    "input_tokens_details": {"cached_tokens": 0},
                    "output_tokens_details": {"reasoning_tokens": 0},
                },
            }
        )

        summary = build_turn_summary(
            response,
            response.model,
            "/v1/responses",
            vector_store_ids=["vs-1"],
            rag_id_mapping={"vs-1": "guides"},
            filter_server_tools=filter_server_tools,
        )

        assert summary.id == "resp-1"
        assert summary.llm_response == "Answer"
        assert [
            (doc.doc_title, doc.source) for doc in summary.referenced_documents
        ] == [("Guide", "guides")]
        assert [(chunk.content, chunk.source) for chunk in summary.rag_chunks] == [
            ("Relevant passage", "guides")
        ]
        assert [call.id for call in summary.tool_calls] == (
            ["search-call"] if filter_server_tools else ["client-call", "search-call"]
        )
        assert [(result.id, result.status) for result in summary.tool_results] == [
            ("search-call", "completed")
        ]
        assert summary.token_usage.input_tokens == 10
        assert summary.token_usage.output_tokens == 4
        assert summary.token_usage.llm_calls == 1

    def test_empty_response_has_no_rag_chunks(self) -> None:
        """Return no chunks when a completed response has no output items."""
        response = OpenAIResponseObject(
            id="resp-1",
            created_at=0,
            model="provider/model",
            status="completed",
            store=False,
            output=[],
        )

        assert not parse_rag_chunks(response)


class TestCreateNewConversation:
    """Tests for creating a conversation through OGX."""

    @pytest.mark.asyncio
    async def test_returns_created_conversation_id(self, mocker: MockerFixture) -> None:
        """Return the backend ID and send an empty metadata map."""
        client = mock_async_ogx_client(mocker)
        client.conversations.create.return_value = mocker.Mock(id="conv-1")

        assert await create_new_conversation(client) == "conv-1"
        client.conversations.create.assert_awaited_once_with(metadata={})

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("backend_status", "http_status"), [(None, 503), (400, 500)]
    )
    async def test_translates_creation_errors(
        self, backend_status: int | None, http_status: int, mocker: MockerFixture
    ) -> None:
        """Distinguish an unavailable backend from a conversation API error."""
        client = mock_async_ogx_client(mocker)
        client.conversations.create.side_effect = ApiException(status=backend_status)

        with pytest.raises(HTTPException) as exc_info:
            await create_new_conversation(client)

        assert exc_info.value.status_code == http_status


class TestExtractAttachmentsText:
    """Tests for collecting inline file data from response input."""

    def test_plain_text_has_no_attachments(self) -> None:
        """Return an empty string for plain text input."""
        assert extract_attachments_text("plain text") == ""

    def test_collects_inline_file_data_in_order(self) -> None:
        """Collect inline data and skip file references, text, and tool calls."""
        assert (
            extract_attachments_text(
                [
                    FunctionCall(call_id="call-1", name="lookup", arguments="{}"),
                    OpenAIResponseMessage(role="user", content="plain text"),
                    OpenAIResponseMessage(
                        role="user",
                        content=[
                            InputTextPart(text="Read these files"),
                            InputFilePart(file_data="first"),
                            InputFilePart(file_id="file-1"),
                        ],
                    ),
                    OpenAIResponseMessage(
                        role="user", content=[InputFilePart(file_data="second")]
                    ),
                ]
            )
            == "first\n\nsecond"
        )


def test_get_zero_usage_includes_token_details() -> None:
    """Return a complete usage object with zero-valued counts."""
    assert get_zero_usage().model_dump() == {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens_details": {"reasoning_tokens": 0},
    }


class TestParseReferencedDocuments:
    """Tests for parse_referenced_documents function."""

    def test_parse_referenced_documents_none_response(self) -> None:
        """Test parsing with None response."""
        result = parse_referenced_documents(None)
        assert not result

    def test_parse_referenced_documents_empty_output(
        self, mocker: MockerFixture
    ) -> None:
        """Test parsing with empty output."""
        mock_response = mocker.Mock()
        mock_response.output = []
        result = parse_referenced_documents(mock_response)
        assert not result

    def test_parse_referenced_documents_file_search_call(
        self, mocker: MockerFixture
    ) -> None:
        """Test parsing from file_search_call results."""
        mock_result1 = mocker.Mock()
        mock_result1.attributes = {
            "link": "https://example.com/doc1",
            "title": "Document 1",
            "document_id": "doc_1",
        }

        mock_result2 = mocker.Mock()
        mock_result2.attributes = {
            "url": "https://example.com/doc2",
            "title": "Document 2",
            "doc_id": "doc_2",
        }

        mock_output_item = mocker.Mock()
        mock_output_item.type = "file_search_call"
        mock_output_item.results = [mock_result1, mock_result2]

        mock_response = mocker.Mock()
        mock_response.output = [mock_output_item]

        result = parse_referenced_documents(mock_response)
        assert len(result) == 2
        assert result[0].doc_title == "Document 1"
        assert result[0].doc_url == AnyUrl("https://example.com/doc1")
        assert result[0].document_id == "doc_1"
        assert result[1].doc_title == "Document 2"
        assert result[1].doc_url == AnyUrl("https://example.com/doc2")
        assert result[1].document_id == "doc_2"

    def test_parse_referenced_documents_message_annotations(
        self, mocker: MockerFixture
    ) -> None:
        """Test parsing from message content annotations - no longer supported."""
        # Message annotations are no longer parsed by parse_referenced_documents
        # This test verifies that message type output items are ignored
        mock_annotation1 = mocker.Mock()
        mock_annotation1.type = "url_citation"
        mock_annotation1.url = "https://example.com/doc1"
        mock_annotation1.title = "Document 1"

        mock_annotation2 = {"type": "file_citation", "filename": "doc2.pdf"}

        mock_part = mocker.Mock()
        mock_part.annotations = [mock_annotation1, mock_annotation2]

        mock_output_item = mocker.Mock()
        mock_output_item.type = "message"
        mock_output_item.content = [mock_part]

        mock_response = mocker.Mock()
        mock_response.output = [mock_output_item]

        result = parse_referenced_documents(mock_response)
        # Message annotations are no longer parsed, so result should be empty
        assert len(result) == 0

    def test_parse_referenced_documents_string_parts_skipped(
        self, mocker: MockerFixture
    ) -> None:
        """Test that message type output items are ignored."""
        # Message annotations are no longer parsed by parse_referenced_documents
        mock_annotation = mocker.Mock()
        mock_annotation.type = "url_citation"
        mock_annotation.url = "https://example.com/doc1"
        mock_annotation.title = "Document 1"

        mock_part = mocker.Mock()
        mock_part.annotations = [mock_annotation]

        mock_output_item = mocker.Mock()
        mock_output_item.type = "message"
        # Include a string part that should be skipped
        mock_output_item.content = ["string part", mock_part]

        mock_response = mocker.Mock()
        mock_response.output = [mock_output_item]

        result = parse_referenced_documents(mock_response)
        # Message type is no longer parsed, so result should be empty
        assert len(result) == 0

    def test_parse_referenced_documents_deduplication(
        self, mocker: MockerFixture
    ) -> None:
        """Test that duplicate documents are deduplicated."""
        mock_result = mocker.Mock()
        mock_result.attributes = {
            "link": "https://example.com/doc1",
            "title": "Document 1",
            "document_id": "doc_1",
        }

        mock_output_item = mocker.Mock()
        mock_output_item.type = "file_search_call"
        mock_output_item.results = [mock_result, mock_result]  # Duplicate

        mock_response = mocker.Mock()
        mock_response.output = [mock_output_item]

        result = parse_referenced_documents(mock_response)
        assert len(result) == 1  # Should be deduplicated


class TestExtractTokenUsage:
    """Tests for extract_token_usage function."""

    @pytest.mark.parametrize(
        ("input_tokens", "output_tokens"),
        [(100, 50), (200, 100)],
        ids=["usage_100_50", "usage_200_100"],
    )
    def test_extract_token_usage_with_usage_object(
        self,
        mocker: MockerFixture,
        input_tokens: int,
        output_tokens: int,
    ) -> None:
        """Test extracting token usage from usage object (mock with input/output tokens)."""
        mock_usage = mocker.Mock()
        mock_usage.input_tokens = input_tokens
        mock_usage.output_tokens = output_tokens

        mocker.patch(
            "utils.responses.extract_provider_and_model_from_model_id",
            return_value=("provider1", "model1"),
        )
        mock_token_usage = mocker.patch(
            "utils.responses.recording.record_llm_token_usage"
        )
        mock_llm_call = mocker.patch("utils.responses.recording.record_llm_call")

        result = extract_token_usage(mock_usage, "provider1/model1", "/test-endpoint")
        assert result.input_tokens == input_tokens
        assert result.output_tokens == output_tokens
        assert result.llm_calls == 1
        mock_token_usage.assert_called_once_with(
            "provider1", "model1", input_tokens, output_tokens, "/test-endpoint"
        )
        mock_llm_call.assert_called_once_with("provider1", "model1", "/test-endpoint")

    def test_extract_token_usage_no_usage(self, mocker: MockerFixture) -> None:
        """Test extracting token usage when usage is None."""
        mocker.patch(
            "utils.responses.extract_provider_and_model_from_model_id",
            return_value=("provider1", "model1"),
        )
        mock_llm_call = mocker.patch("utils.responses.recording.record_llm_call")

        result = extract_token_usage(None, "provider1/model1", "/test-endpoint")
        assert result.input_tokens == 0
        assert result.output_tokens == 0
        assert result.llm_calls == 1
        mock_llm_call.assert_called_once_with("provider1", "model1", "/test-endpoint")

    def test_extract_token_usage_zero_tokens(self, mocker: MockerFixture) -> None:
        """Test extracting token usage when tokens are 0."""
        mock_usage = mocker.Mock()
        mock_usage.input_tokens = 0
        mock_usage.output_tokens = 0

        mocker.patch(
            "utils.responses.extract_provider_and_model_from_model_id",
            return_value=("provider1", "model1"),
        )
        mock_token_usage = mocker.patch(
            "utils.responses.recording.record_llm_token_usage"
        )
        mock_llm_call = mocker.patch("utils.responses.recording.record_llm_call")

        result = extract_token_usage(mock_usage, "provider1/model1", "/test-endpoint")
        assert result.input_tokens == 0
        assert result.output_tokens == 0
        mock_token_usage.assert_called_once_with(
            "provider1", "model1", 0, 0, "/test-endpoint"
        )
        mock_llm_call.assert_called_once_with("provider1", "model1", "/test-endpoint")

    def test_extract_token_usage_none_response(self, mocker: MockerFixture) -> None:
        """Test extracting token usage with None response."""
        mocker.patch(
            "utils.responses.extract_provider_and_model_from_model_id",
            return_value=("provider1", "model1"),
        )
        mock_llm_call = mocker.patch("utils.responses.recording.record_llm_call")

        result = extract_token_usage(None, "provider1/model1", "/test-endpoint")
        assert result.input_tokens == 0
        assert result.output_tokens == 0
        mock_llm_call.assert_called_once_with("provider1", "model1", "/test-endpoint")


class TestBuildToolCallSummary:
    """Tests for build_tool_call_summary function."""

    def test_build_tool_call_summary_function_call(self, mocker: MockerFixture) -> None:
        """Test building summary for function_call."""
        mock_item = mocker.Mock(spec=FunctionCall)
        mock_item.type = "function_call"
        mock_item.call_id = "call_123"
        mock_item.name = "test_function"
        mock_item.arguments = '{"arg1": "value1"}'

        mocker.patch(
            "utils.responses.parse_arguments_string", return_value={"arg1": "value1"}
        )

        call_summary, result_summary = build_tool_call_summary(mock_item)
        assert call_summary is not None
        assert call_summary.name == "test_function"
        assert call_summary.args == {"arg1": "value1"}
        assert result_summary is None

    def test_build_tool_call_summary_file_search_call(
        self, mocker: MockerFixture
    ) -> None:
        """Test building summary for file_search_call."""
        mock_result = mocker.Mock()
        mock_result.text = "chunk text"
        mock_result.filename = "doc.pdf"
        mock_result.score = 0.9
        mock_result.attributes = {}
        mock_result.model_dump = mocker.Mock(
            return_value={
                "text": "chunk text",
                "filename": "doc.pdf",
                "score": 0.9,
                "attributes": {},
            }
        )

        mock_item = mocker.Mock(spec=FileSearchCall)
        mock_item.type = "file_search_call"
        mock_item.id = "search_123"
        mock_item.queries = ["query1"]
        mock_item.results = [mock_result]
        mock_item.status = "success"

        call_summary, result_summary = build_tool_call_summary(mock_item)

        assert call_summary is not None
        assert call_summary.name == "file_search"
        assert result_summary is not None
        assert result_summary.status == "success"
        assert "results" in json.loads(result_summary.content)

    def test_build_tool_call_summary_web_search_call(
        self, mocker: MockerFixture
    ) -> None:
        """Test building summary for web_search_call."""
        mock_item = mocker.Mock(spec=WebSearchCall)
        mock_item.type = "web_search_call"
        mock_item.id = "web_123"
        mock_item.status = "success"

        call_summary, result_summary = build_tool_call_summary(mock_item)

        assert call_summary is not None
        assert call_summary.name == "web_search"
        assert result_summary is not None
        assert result_summary.status == "success"

    def test_build_tool_call_summary_mcp_call(self, mocker: MockerFixture) -> None:
        """Test building summary for mcp_call."""
        mock_item = mocker.Mock(spec=MCPCall)
        mock_item.type = "mcp_call"
        mock_item.id = "mcp_123"
        mock_item.name = "mcp_tool"
        mock_item.arguments = '{"arg": "value"}'
        mock_item.server_label = "test_server"
        mock_item.error = None
        mock_item.output = "output"

        mocker.patch(
            "utils.responses.parse_arguments_string", return_value={"arg": "value"}
        )

        call_summary, result_summary = build_tool_call_summary(mock_item)
        assert call_summary is not None
        assert call_summary.name == "mcp_tool"
        assert call_summary.args["server_label"] == "test_server"
        assert result_summary is not None
        assert result_summary.status == "success"

    def test_build_tool_call_summary_mcp_call_with_error(
        self, mocker: MockerFixture
    ) -> None:
        """Test building summary for mcp_call with error."""
        mock_item = mocker.Mock(spec=MCPCall)
        mock_item.type = "mcp_call"
        mock_item.id = "mcp_123"
        mock_item.name = "mcp_tool"
        mock_item.arguments = "{}"
        mock_item.server_label = None
        mock_item.error = "Error occurred"
        mock_item.output = None

        mocker.patch("utils.responses.parse_arguments_string", return_value={})

        _call_summary, result_summary = build_tool_call_summary(mock_item)
        assert result_summary is not None
        assert result_summary.status == "failure"
        assert result_summary.content == "Error occurred"

    def test_build_tool_call_summary_mcp_list_tools(
        self, mocker: MockerFixture
    ) -> None:
        """Test building summary for mcp_list_tools."""
        mock_tool = mocker.Mock()
        mock_tool.name = "tool1"
        mock_tool.description = "Description"
        mock_tool.input_schema = {"type": "object"}

        mock_item = mocker.Mock(spec=MCPListTools)
        mock_item.type = "mcp_list_tools"
        mock_item.id = "list_123"
        mock_item.server_label = "test_server"
        mock_item.tools = [mock_tool]

        call_summary, result_summary = build_tool_call_summary(mock_item)

        assert call_summary is not None
        assert call_summary.name == "mcp_list_tools"
        assert result_summary is not None
        assert "tools" in json.loads(result_summary.content)

    def test_build_tool_call_summary_mcp_approval_request(
        self, mocker: MockerFixture
    ) -> None:
        """Test building summary for mcp_approval_request."""
        mock_item = mocker.Mock(spec=MCPApprovalRequest)
        mock_item.type = "mcp_approval_request"
        mock_item.id = "approval_123"
        mock_item.name = "approve_action"
        mock_item.arguments = '{"action": "delete"}'

        mocker.patch(
            "utils.responses.parse_arguments_string", return_value={"action": "delete"}
        )

        call_summary, result_summary = build_tool_call_summary(mock_item)
        assert call_summary is not None
        assert call_summary.name == "approve_action"
        assert result_summary is None

    def test_build_tool_call_summary_mcp_approval_response(
        self, mocker: MockerFixture
    ) -> None:
        """Test building summary for mcp_approval_response."""
        mock_item = mocker.Mock(spec=MCPApprovalResponse)
        mock_item.type = "mcp_approval_response"
        mock_item.approval_request_id = "request_123"
        mock_item.approve = True
        mock_item.reason = "Approved"

        call_summary, result_summary = build_tool_call_summary(mock_item)

        assert call_summary is None
        assert result_summary is not None
        assert result_summary.status == "success"
        assert "reason" in json.loads(result_summary.content)

    def test_build_tool_call_summary_unknown_type(self, mocker: MockerFixture) -> None:
        """Test building summary for unknown type returns None."""
        mock_item = mocker.Mock()
        mock_item.type = "unknown_type"

        call_summary, result_summary = build_tool_call_summary(mock_item)
        assert call_summary is None
        assert result_summary is None


class TestExtractRagChunksFromFileSearchItem:
    """Tests for extract_rag_chunks_from_file_search_item function."""

    def test_extract_rag_chunks_with_results(self, mocker: MockerFixture) -> None:
        """Test extracting RAG chunks from file search results."""
        mock_result1 = mocker.Mock()
        mock_result1.text = "chunk 1"
        mock_result1.filename = "doc1.pdf"
        mock_result1.score = 0.9
        mock_result1.attributes = {}

        mock_result2 = mocker.Mock()
        mock_result2.text = "chunk 2"
        mock_result2.filename = "doc2.pdf"
        mock_result2.score = 0.8
        mock_result2.attributes = {}

        mock_item = mocker.Mock(spec=FileSearchCall)
        mock_item.results = [mock_result1, mock_result2]

        rag_chunks = extract_rag_chunks_from_file_search_item(mock_item)

        assert len(rag_chunks) == 2
        assert rag_chunks[0].content == "chunk 1"
        assert rag_chunks[0].source is None
        assert rag_chunks[0].score == 0.9

    def test_extract_rag_chunks_no_results(self, mocker: MockerFixture) -> None:
        """Test extracting RAG chunks when results is None."""
        mock_item = mocker.Mock(spec=FileSearchCall)
        mock_item.results = None

        rag_chunks = extract_rag_chunks_from_file_search_item(mock_item)
        assert len(rag_chunks) == 0


class TestParseArgumentsString:
    """Tests for parse_arguments_string function."""

    def test_parse_arguments_string_valid_json(self) -> None:
        """Test parsing valid JSON string."""
        result = parse_arguments_string('{"key": "value", "num": 123}')
        assert result == {"key": "value", "num": 123}

    def test_parse_arguments_string_wrapped_content(self) -> None:
        """Test parsing string that needs wrapping."""
        result = parse_arguments_string('"key": "value"')
        assert result == {"key": "value"}

    def test_parse_arguments_string_invalid_json(self) -> None:
        """Test parsing invalid JSON falls back to args wrapper."""
        result = parse_arguments_string("not json at all")
        assert result == {"args": "not json at all"}

    def test_parse_arguments_string_non_dict_json(self) -> None:
        """Test parsing JSON that's not a dict falls back."""
        result = parse_arguments_string('["array", "not", "dict"]')
        assert result == {"args": '["array", "not", "dict"]'}

    def test_parse_arguments_string_empty_string(self) -> None:
        """Test parsing empty string."""
        result = parse_arguments_string("")
        assert result == {"args": ""}


class TestBuildMCPToolCallFromArgumentsDone:
    """Tests for build_mcp_tool_call_from_arguments_done function."""

    def test_build_mcp_tool_call_with_valid_item(self) -> None:
        """Test building MCP tool call with valid item info."""
        mcp_call_items = {0: ("call_123", "test_tool")}
        tool_call = build_mcp_tool_call_from_arguments_done(
            output_index=0,
            arguments='{"param": "value"}',
            mcp_call_items=mcp_call_items,
        )

        assert tool_call is not None
        assert tool_call.id == "call_123"
        assert tool_call.name == "test_tool"
        assert tool_call.type == "mcp_call"
        assert tool_call.args == {"param": "value"}
        # Item should be removed from dict
        assert 0 not in mcp_call_items

    def test_build_mcp_tool_call_with_missing_item(self) -> None:
        """Test building MCP tool call when item info is missing."""
        mcp_call_items: dict[int, tuple[str, str]] = {}
        tool_call = build_mcp_tool_call_from_arguments_done(
            output_index=0,
            arguments='{"param": "value"}',
            mcp_call_items=mcp_call_items,
        )

        assert tool_call is None

    def test_build_mcp_tool_call_parses_arguments(self) -> None:
        """Test that arguments are properly parsed."""
        mcp_call_items = {1: ("call_456", "another_tool")}
        tool_call = build_mcp_tool_call_from_arguments_done(
            output_index=1,
            arguments='{"key1": "val1", "key2": 42}',
            mcp_call_items=mcp_call_items,
        )

        assert tool_call is not None
        assert tool_call.args == {"key1": "val1", "key2": 42}


class TestBuildToolResultFromMCPOutputItemDone:
    """Tests for build_tool_result_from_mcp_output_item_done function."""

    def test_build_mcp_tool_result_success(self, mocker: MockerFixture) -> None:
        """Test building MCP tool result for successful call."""
        mock_item = mocker.Mock(spec=MCPCall)
        mock_item.id = "call_123"
        mock_item.error = None
        mock_item.output = "Success output"

        result = build_tool_result_from_mcp_output_item_done(mock_item)

        assert result.id == "call_123"
        assert result.status == "success"
        assert result.content == "Success output"
        assert result.type == "mcp_call"
        assert result.round == 1

    def test_build_mcp_tool_result_failure(self, mocker: MockerFixture) -> None:
        """Test building MCP tool result for failed call."""
        mock_item = mocker.Mock(spec=MCPCall)
        mock_item.id = "call_456"
        mock_item.error = "Error message"
        mock_item.output = None

        result = build_tool_result_from_mcp_output_item_done(mock_item)

        assert result.id == "call_456"
        assert result.status == "failure"
        assert result.content == "Error message"
        assert result.type == "mcp_call"

    def test_build_mcp_tool_result_empty_output(self, mocker: MockerFixture) -> None:
        """Test building MCP tool result with empty output."""
        mock_item = mocker.Mock(spec=MCPCall)
        mock_item.id = "call_789"
        mock_item.error = None
        mock_item.output = ""

        result = build_tool_result_from_mcp_output_item_done(mock_item)

        assert result.status == "success"
        assert result.content == ""

    def test_build_mcp_tool_result_none_output(self, mocker: MockerFixture) -> None:
        """Test building MCP tool result with None output."""
        mock_item = mocker.Mock(spec=MCPCall)
        mock_item.id = "call_999"
        mock_item.error = None
        mock_item.output = None

        result = build_tool_result_from_mcp_output_item_done(mock_item)

        assert result.status == "success"
        assert result.content == ""


class TestResolveSourceForResult:
    """Tests for resolve_source_for_result function."""

    def test_single_store_mapped(self) -> None:
        """Test resolution with single vector store that has a mapping."""
        source = resolve_source_for_result({}, ["vs-001"], {"vs-001": "ocp-4.18-docs"})
        assert source == "ocp-4.18-docs"

    def test_single_store_unmapped(self) -> None:
        """Test resolution with single vector store without mapping returns raw store ID."""
        source = resolve_source_for_result({}, ["vs-unknown"], {})
        assert source == "vs-unknown"

    def test_multiple_stores_with_attribute(self) -> None:
        """Test resolution with multiple stores using vector_store_id attribute."""
        source = resolve_source_for_result(
            {"vector_store_id": "vs-002"},
            ["vs-001", "vs-002"],
            {"vs-001": "ocp-4.18-docs", "vs-002": "rhel-9-docs"},
        )
        assert source == "rhel-9-docs"

    def test_multiple_stores_no_attribute(self) -> None:
        """Test resolution with multiple stores and empty attributes returns None."""
        source = resolve_source_for_result(
            {},
            ["vs-001", "vs-002"],
            {"vs-001": "ocp-4.18-docs", "vs-002": "rhel-9-docs"},
        )
        assert source is None

    def test_no_stores(self) -> None:
        """Test resolution with no vector stores returns None."""
        source = resolve_source_for_result({}, [], {})
        assert source is None

    def test_multiple_stores_attribute_not_in_mapping(self) -> None:
        """Test resolution when attribute store ID is not in mapping returns raw store ID."""
        source = resolve_source_for_result(
            {"vector_store_id": "vs-unknown"},
            ["vs-001", "vs-002"],
            {"vs-001": "ocp-docs"},
        )
        assert source == "vs-unknown"

    def test_multiple_stores_source_attribute_fallback(self) -> None:
        """Test resolution falls back to source attribute when no vector_store_id."""
        source = resolve_source_for_result(
            {"source": "ocp-documentation"},
            ["vs-001", "vs-002"],
            {"vs-001": "ocp-4.18-docs"},
        )
        assert source == "ocp-documentation"

    def test_multiple_stores_source_attribute_ignores_mapping(self) -> None:
        """Test source attribute is returned directly without rag_id_mapping lookup."""
        source = resolve_source_for_result(
            {"source": "custom-index"},
            ["vs-001", "vs-002"],
            {"custom-index": "should-not-be-used"},
        )
        assert source == "custom-index"

    def test_multiple_stores_source_preferred_over_vector_store_id(self) -> None:
        """Test source attribute takes precedence over vector_store_id."""
        source = resolve_source_for_result(
            {
                "vector_store_id": "vs-002",
                "source": "ocp-documentation",
            },
            ["vs-001", "vs-002"],
            {"vs-002": "rhel-9-docs"},
        )
        assert source == "ocp-documentation"

    def test_multiple_stores_no_vector_store_id_no_source(self) -> None:
        """Test resolution returns None when neither vector_store_id nor source present."""
        source = resolve_source_for_result(
            {"title": "some doc"},
            ["vs-001", "vs-002"],
            {"vs-001": "ocp-docs"},
        )
        assert source is None


class TestBuildChunkAttributes:
    """Tests for _build_chunk_attributes function."""

    def test_with_dict_attributes(self, mocker: MockerFixture) -> None:
        """Test extraction of dict attributes."""
        mock_result = mocker.Mock()
        mock_result.attributes = {"title": "My Doc", "url": "https://example.com"}

        attrs = _build_chunk_attributes(mock_result)
        assert attrs == {"title": "My Doc", "url": "https://example.com"}

    def test_with_empty_dict(self, mocker: MockerFixture) -> None:
        """Test extraction returns None for empty dict."""
        mock_result = mocker.Mock()
        mock_result.attributes = {}

        attrs = _build_chunk_attributes(mock_result)
        assert attrs is None

    def test_with_none_attributes(self, mocker: MockerFixture) -> None:
        """Test extraction returns None when no attributes."""
        mock_result = mocker.Mock()
        mock_result.attributes = None

        attrs = _build_chunk_attributes(mock_result)
        assert attrs is None

    def test_with_no_attributes_attr(self, mocker: MockerFixture) -> None:
        """Test extraction returns None when result has no attributes attr."""
        result = mocker.Mock(spec=[])
        attrs = _build_chunk_attributes(result)
        assert attrs is None


class TestExtractVectorStoreIdsFromTools:
    """Tests for extract_vector_store_ids_from_tools function."""

    def test_with_file_search_tool(self) -> None:
        """Test extraction from file_search tool definition."""
        tools = [
            InputToolFileSearch(vector_store_ids=["vs-1", "vs-2"]),
            InputToolMCP(server_label="test", server_url="http://test"),
        ]
        result = extract_vector_store_ids_from_tools(tools)
        assert result == ["vs-1", "vs-2"]

    def test_with_no_file_search(self) -> None:
        """Test extraction returns empty list when no file_search tool."""
        tools = [InputToolMCP(server_label="test", server_url="http://test")]
        result = extract_vector_store_ids_from_tools(tools)
        assert not result

    def test_with_none_tools(self) -> None:
        """Test extraction returns empty list for None tools."""
        result = extract_vector_store_ids_from_tools(None)
        assert not result

    def test_with_empty_tools(self) -> None:
        """Test extraction returns empty list for empty tools list."""
        result = extract_vector_store_ids_from_tools([])
        assert not result


class TestExtractRagChunksWithIndexResolution:
    """Tests for extract_rag_chunks_from_file_search_item with index resolution."""

    def test_chunks_resolved_single_store(self, mocker: MockerFixture) -> None:
        """Test RAG chunk source is resolved with single vector store."""
        mock_result = mocker.Mock()
        mock_result.text = "content"
        mock_result.filename = "file-6376abcd"
        mock_result.score = 0.95
        mock_result.attributes = {"title": "OCP Docs"}

        mock_item = mocker.Mock(spec=FileSearchCall)
        mock_item.results = [mock_result]

        rag_chunks = extract_rag_chunks_from_file_search_item(
            mock_item,
            vector_store_ids=["vs-001"],
            rag_id_mapping={"vs-001": "ocp-4.18-docs"},
        )

        assert len(rag_chunks) == 1
        assert rag_chunks[0].source == "ocp-4.18-docs"
        assert rag_chunks[0].attributes == {"title": "OCP Docs"}
        assert rag_chunks[0].content == "content"
        assert rag_chunks[0].score == 0.95

    def test_chunks_no_mapping_falls_back(self, mocker: MockerFixture) -> None:
        """Test RAG chunk source is None with empty attributes and no vector stores."""
        mock_result = mocker.Mock()
        mock_result.text = "content"
        mock_result.filename = "file-abc"
        mock_result.score = 0.5
        mock_result.attributes = {}

        mock_item = mocker.Mock(spec=FileSearchCall)
        mock_item.results = [mock_result]

        rag_chunks = extract_rag_chunks_from_file_search_item(mock_item)

        assert len(rag_chunks) == 1
        assert rag_chunks[0].source is None
        assert rag_chunks[0].attributes is None

    def test_chunks_multiple_stores_attribute_resolution(
        self, mocker: MockerFixture
    ) -> None:
        """Test RAG chunk source resolved via attributes with multiple stores."""
        mock_result = mocker.Mock()
        mock_result.text = "content"
        mock_result.filename = "file-xyz"
        mock_result.score = 0.8
        mock_result.attributes = {"vector_store_id": "vs-002", "title": "RHEL"}

        mock_item = mocker.Mock(spec=FileSearchCall)
        mock_item.results = [mock_result]

        rag_chunks = extract_rag_chunks_from_file_search_item(
            mock_item,
            vector_store_ids=["vs-001", "vs-002"],
            rag_id_mapping={"vs-001": "ocp-docs", "vs-002": "rhel-9-docs"},
        )

        assert len(rag_chunks) == 1
        assert rag_chunks[0].source == "rhel-9-docs"
        assert rag_chunks[0].attributes == {
            "vector_store_id": "vs-002",
            "title": "RHEL",
        }


class TestBuildToolCallSummaryWithIndexResolution:
    """Tests for build_tool_call_summary with index resolution."""

    def test_file_search_with_mapping(self, mocker: MockerFixture) -> None:
        """Test that extract_rag_chunks_from_file_search_item resolves mapping."""
        mock_result = mocker.Mock()
        mock_result.text = "chunk text"
        mock_result.filename = "file-uuid"
        mock_result.score = 0.9
        mock_result.attributes = {"title": "Doc Title"}
        mock_result.model_dump = mocker.Mock(
            return_value={
                "text": "chunk text",
                "filename": "file-uuid",
                "score": 0.9,
                "attributes": {"title": "Doc Title"},
            }
        )

        mock_item = mocker.Mock(spec=FileSearchCall)
        mock_item.type = "file_search_call"
        mock_item.id = "search_456"
        mock_item.queries = ["what is OCP?"]
        mock_item.results = [mock_result]
        mock_item.status = "success"

        call_summary, result_summary = build_tool_call_summary(mock_item)

        rag_chunks = extract_rag_chunks_from_file_search_item(
            mock_item,
            vector_store_ids=["vs-001"],
            rag_id_mapping={"vs-001": "ocp-4.18-docs"},
        )

        assert len(rag_chunks) == 1
        assert rag_chunks[0].source == "ocp-4.18-docs"
        assert rag_chunks[0].attributes == {"title": "Doc Title"}
        assert call_summary is not None
        assert result_summary is not None

    def test_file_search_without_mapping(self, mocker: MockerFixture) -> None:
        """Test that build_tool_call_summary works without mapping (backward compat)."""
        mock_result = mocker.Mock()
        mock_result.text = "chunk text"
        mock_result.filename = "doc.pdf"
        mock_result.score = 0.9
        mock_result.attributes = {}
        mock_result.model_dump = mocker.Mock(
            return_value={
                "text": "chunk text",
                "filename": "doc.pdf",
                "score": 0.9,
                "attributes": {},
            }
        )

        mock_item = mocker.Mock(spec=FileSearchCall)
        mock_item.type = "file_search_call"
        mock_item.id = "search_789"
        mock_item.queries = ["query"]
        mock_item.results = [mock_result]
        mock_item.status = "success"

        call_summary, _ = build_tool_call_summary(mock_item)

        rag_chunks = extract_rag_chunks_from_file_search_item(mock_item)

        assert len(rag_chunks) == 1
        assert rag_chunks[0].source is None
        assert rag_chunks[0].attributes is None
        assert call_summary is not None


class TestParseReferencedDocumentsWithSource:
    """Tests for parse_referenced_documents with source resolution."""

    def test_single_store_source_populated(self, mocker: MockerFixture) -> None:
        """Test that source is populated on referenced documents with single store."""
        mock_result = mocker.Mock()
        mock_result.attributes = {
            "url": "https://docs.example.com/page",
            "title": "Example Page",
            "document_id": "doc_page_1",
        }

        mock_output = mocker.Mock()
        mock_output.type = "file_search_call"
        mock_output.results = [mock_result]

        mock_response = mocker.Mock()
        mock_response.output = [mock_output]

        docs = parse_referenced_documents(
            mock_response,
            vector_store_ids=["vs-001"],
            rag_id_mapping={"vs-001": "ocp-4.18-docs"},
        )

        assert len(docs) == 1
        assert docs[0].source == "ocp-4.18-docs"
        assert docs[0].doc_title == "Example Page"

    def test_no_mapping_source_is_none(self, mocker: MockerFixture) -> None:
        """Test that source is None when no mapping provided."""
        mock_result = mocker.Mock()
        mock_result.attributes = {"title": "Doc", "document_id": "doc_no_mapping"}

        mock_output = mocker.Mock()
        mock_output.type = "file_search_call"
        mock_output.results = [mock_result]

        mock_response = mocker.Mock()
        mock_response.output = [mock_output]

        docs = parse_referenced_documents(mock_response)

        assert len(docs) == 1
        assert docs[0].source is None

    def test_multiple_stores_source_is_none(self, mocker: MockerFixture) -> None:
        """Test that source is None with multiple stores (ambiguous)."""
        mock_result = mocker.Mock()
        mock_result.attributes = {"title": "Doc", "document_id": "doc_multi_stores"}

        mock_output = mocker.Mock()
        mock_output.type = "file_search_call"
        mock_output.results = [mock_result]

        mock_response = mocker.Mock()
        mock_response.output = [mock_output]

        docs = parse_referenced_documents(
            mock_response,
            vector_store_ids=["vs-001", "vs-002"],
            rag_id_mapping={"vs-001": "ocp-docs", "vs-002": "rhel-docs"},
        )

        assert len(docs) == 1
        assert docs[0].source is None


class TestBuildOkpDocUrl:
    """Tests for _build_okp_doc_url OKP URL construction."""

    def test_online_mode_uses_reference_url(self, mocker: MockerFixture) -> None:
        """Test that online mode (offline=False) uses reference_url."""
        mock_okp = mocker.Mock()
        mock_okp.offline = False
        mock_okp.rhokp_url = "https://docs.openshift.com"
        mock_config = mocker.Mock()
        mock_config.okp = mock_okp
        mocker.patch("utils.responses.configuration", mock_config)

        url = _build_okp_doc_url(
            {
                "reference_url": "/docs/pipelines/config.html",
                "source_path": "pipelines/config.html",
            }
        )
        assert url == "https://docs.openshift.com/docs/pipelines/config.html"

    def test_offline_mode_uses_source_path(self, mocker: MockerFixture) -> None:
        """Test that offline mode (offline=True) uses source_path."""
        mock_okp = mocker.Mock()
        mock_okp.offline = True
        mock_okp.rhokp_url = "https://docs.openshift.com"
        mock_config = mocker.Mock()
        mock_config.okp = mock_okp
        mocker.patch("utils.responses.configuration", mock_config)

        url = _build_okp_doc_url(
            {
                "reference_url": "/docs/pipelines/config.html",
                "source_path": "pipelines/config.html",
            }
        )
        assert url == "https://docs.openshift.com/pipelines/config.html"

    def test_online_falls_back_to_doc_id(self, mocker: MockerFixture) -> None:
        """Test online mode falls back to doc_id when reference_url is absent."""
        mock_okp = mocker.Mock()
        mock_okp.offline = False
        mock_okp.rhokp_url = "https://docs.openshift.com"
        mock_config = mocker.Mock()
        mock_config.okp = mock_okp
        mocker.patch("utils.responses.configuration", mock_config)

        url = _build_okp_doc_url({"doc_id": "some-doc-id"})
        assert url == "https://docs.openshift.com/some-doc-id"

    def test_offline_falls_back_to_doc_id(self, mocker: MockerFixture) -> None:
        """Test offline mode falls back to doc_id when source_path is absent."""
        mock_okp = mocker.Mock()
        mock_okp.offline = True
        mock_okp.rhokp_url = "https://docs.openshift.com"
        mock_config = mocker.Mock()
        mock_config.okp = mock_okp
        mocker.patch("utils.responses.configuration", mock_config)

        url = _build_okp_doc_url({"doc_id": "some-doc-id"})
        assert url == "https://docs.openshift.com/some-doc-id"

    def test_returns_none_when_no_reference(self, mocker: MockerFixture) -> None:
        """Test returns None when no reference_url, source_path, or doc_id."""
        mock_okp = mocker.Mock()
        mock_okp.offline = False
        mock_okp.rhokp_url = "https://docs.openshift.com"
        mock_config = mocker.Mock()
        mock_config.okp = mock_okp
        mocker.patch("utils.responses.configuration", mock_config)

        url = _build_okp_doc_url({"title": "Some Doc"})
        assert url is None

    def test_uses_default_url_when_rhokp_url_is_none(
        self, mocker: MockerFixture
    ) -> None:
        """Test uses RH_SERVER_OKP_DEFAULT_URL when rhokp_url is not configured."""
        mock_okp = mocker.Mock()
        mock_okp.offline = False
        mock_okp.rhokp_url = None
        mock_config = mocker.Mock()
        mock_config.okp = mock_okp
        mocker.patch("utils.responses.configuration", mock_config)

        url = _build_okp_doc_url({"reference_url": "/docs/page.html"})
        assert url == "http://localhost:8081/docs/page.html"


class TestParseReferencedDocumentsOkp:
    """Tests for parse_referenced_documents with OKP/Solr file_search results."""

    def test_okp_online_builds_full_url(self, mocker: MockerFixture) -> None:
        """Test OKP result builds full URL from reference_url in online mode."""
        mock_okp = mocker.Mock()
        mock_okp.offline = False
        mock_okp.rhokp_url = "https://docs.openshift.com"
        mock_config = mocker.Mock()
        mock_config.okp = mock_okp
        mocker.patch("utils.responses.configuration", mock_config)

        mock_result = mocker.Mock()
        mock_result.attributes = {
            "reference_url": "/docs/pipelines/config.html",
            "source_path": "pipelines/config.html",
            "title": "Pipeline Config",
            "doc_id": "doc-001",
            "source": "okp",
        }

        mock_output = mocker.Mock()
        mock_output.type = "file_search_call"
        mock_output.results = [mock_result]

        mock_response = mocker.Mock()
        mock_response.output = [mock_output]

        docs = parse_referenced_documents(
            mock_response,
            vector_store_ids=["portal-rag"],
            rag_id_mapping={"portal-rag": "okp"},
        )

        assert len(docs) == 1
        assert (
            str(docs[0].doc_url)
            == "https://docs.openshift.com/docs/pipelines/config.html"
        )
        assert docs[0].doc_title == "Pipeline Config"
        assert docs[0].source == "okp"

    def test_okp_offline_builds_url_from_source_path(
        self, mocker: MockerFixture
    ) -> None:
        """Test OKP result builds URL from source_path in offline mode."""
        mock_okp = mocker.Mock()
        mock_okp.offline = True
        mock_okp.rhokp_url = "https://docs.openshift.com"
        mock_config = mocker.Mock()
        mock_config.okp = mock_okp
        mocker.patch("utils.responses.configuration", mock_config)

        mock_result = mocker.Mock()
        mock_result.attributes = {
            "reference_url": "/docs/pipelines/config.html",
            "source_path": "pipelines/config.html",
            "title": "Pipeline Config",
            "doc_id": "doc-001",
            "source": "okp",
        }

        mock_output = mocker.Mock()
        mock_output.type = "file_search_call"
        mock_output.results = [mock_result]

        mock_response = mocker.Mock()
        mock_response.output = [mock_output]

        docs = parse_referenced_documents(
            mock_response,
            vector_store_ids=["portal-rag"],
            rag_id_mapping={"portal-rag": "okp"},
        )

        assert len(docs) == 1
        assert (
            str(docs[0].doc_url) == "https://docs.openshift.com/pipelines/config.html"
        )
        assert docs[0].source == "okp"

    def test_okp_multistore_detected_via_source_attribute(
        self, mocker: MockerFixture
    ) -> None:
        """Test OKP detected in multi-store scenario via source attribute."""
        mock_okp = mocker.Mock()
        mock_okp.offline = False
        mock_okp.rhokp_url = "https://docs.openshift.com"
        mock_config = mocker.Mock()
        mock_config.okp = mock_okp
        mocker.patch("utils.responses.configuration", mock_config)

        mock_result = mocker.Mock()
        mock_result.attributes = {
            "reference_url": "/docs/builds.html",
            "title": "Builds",
            "source": "okp",
        }

        mock_output = mocker.Mock()
        mock_output.type = "file_search_call"
        mock_output.results = [mock_result]

        mock_response = mocker.Mock()
        mock_response.output = [mock_output]

        docs = parse_referenced_documents(
            mock_response,
            vector_store_ids=["portal-rag", "byok-store"],
            rag_id_mapping={"portal-rag": "okp", "byok-store": "my-docs"},
        )

        assert len(docs) == 1
        assert str(docs[0].doc_url) == "https://docs.openshift.com/docs/builds.html"
        assert docs[0].source == "okp"

    def test_non_okp_result_unaffected(self, mocker: MockerFixture) -> None:
        """Test non-OKP results still use existing doc_url/url attribute lookup."""
        mock_result = mocker.Mock()
        mock_result.attributes = {
            "url": "https://example.com/byok-doc",
            "title": "BYOK Doc",
            "document_id": "byok-001",
        }

        mock_output = mocker.Mock()
        mock_output.type = "file_search_call"
        mock_output.results = [mock_result]

        mock_response = mocker.Mock()
        mock_response.output = [mock_output]

        docs = parse_referenced_documents(
            mock_response,
            vector_store_ids=["byok-store"],
            rag_id_mapping={"byok-store": "my-docs"},
        )

        assert len(docs) == 1
        assert str(docs[0].doc_url) == "https://example.com/byok-doc"
        assert docs[0].source == "my-docs"


class TestGetRAGToolsWithConfig:
    """Tests for get_rag_tools with configuration checks."""

    def test_returns_empty_when_no_vector_store_ids(self) -> None:
        """Test get_rag_tools returns empty list when no vector store IDs are provided."""
        # pylint: disable-next=use-implicit-booleaness-not-comparison
        assert get_rag_tools([]) == []

    def test_returns_tools_when_stores_provided(self) -> None:
        """Test get_rag_tools returns tools when vector store IDs are provided."""
        tools = get_rag_tools(["vs1"])
        assert tools is not None
        assert tools[0].type == constants.DEFAULT_RAG_TOOL
        assert tools[0].vector_store_ids == ["vs1"]


class TestIsServerDeployedOutput:
    """Tests for is_server_deployed_output function."""

    def test_function_call_returns_false(self, mocker: MockerFixture) -> None:
        """Test that function_call items are always client-side."""
        item = mocker.Mock()
        item.type = "function_call"
        assert is_server_deployed_output(item) is False

    def test_mcp_call_server_label_matches(self, mocker: MockerFixture) -> None:
        """Test mcp_call with matching server_label is server-deployed."""
        mock_config = mocker.Mock()
        mock_server = mocker.Mock()
        mock_server.name = "my-server"
        mock_config.mcp_servers = [mock_server]
        mocker.patch("utils.responses.configuration", mock_config)

        item = mocker.Mock()
        item.type = "mcp_call"
        item.server_label = "my-server"
        assert is_server_deployed_output(item) is True

    def test_mcp_call_server_label_not_configured(self, mocker: MockerFixture) -> None:
        """Test mcp_call with non-matching server_label is client-side."""
        mock_config = mocker.Mock()
        mock_server = mocker.Mock()
        mock_server.name = "server-a"
        mock_config.mcp_servers = [mock_server]
        mocker.patch("utils.responses.configuration", mock_config)

        item = mocker.Mock()
        item.type = "mcp_call"
        item.server_label = "client-server"
        assert is_server_deployed_output(item) is False

    def test_mcp_list_tools_server_deployed(self, mocker: MockerFixture) -> None:
        """Test mcp_list_tools with matching server_label is server-deployed."""
        mock_config = mocker.Mock()
        mock_server = mocker.Mock()
        mock_server.name = "fs"
        mock_config.mcp_servers = [mock_server]
        mocker.patch("utils.responses.configuration", mock_config)

        item = mocker.Mock()
        item.type = "mcp_list_tools"
        item.server_label = "fs"
        assert is_server_deployed_output(item) is True

    def test_mcp_approval_request_client_side(self, mocker: MockerFixture) -> None:
        """Test mcp_approval_request with unmatched label is client-side."""
        mock_config = mocker.Mock()
        mock_config.mcp_servers = []
        mocker.patch("utils.responses.configuration", mock_config)

        item = mocker.Mock()
        item.type = "mcp_approval_request"
        item.server_label = "client-mcp"
        assert is_server_deployed_output(item) is False

    def test_mcp_call_no_server_label(self, mocker: MockerFixture) -> None:
        """Test mcp_call without server_label returns True (default server-side)."""
        item = mocker.Mock()
        item.type = "mcp_call"
        item.server_label = None
        assert is_server_deployed_output(item) is True

    def test_message_returns_true(self) -> None:
        """Test message items are treated as server-side."""
        item = make_output_item(item_type="message", role="assistant", content="hi")
        assert is_server_deployed_output(item) is True

    def test_file_search_call_returns_true(self, mocker: MockerFixture) -> None:
        """Test file_search_call items are treated as server-side."""
        item = mocker.Mock()
        item.type = "file_search_call"
        assert is_server_deployed_output(item) is True

    def test_web_search_call_returns_true(self, mocker: MockerFixture) -> None:
        """Test web_search_call items are treated as server-side."""
        item = mocker.Mock()
        item.type = "web_search_call"
        assert is_server_deployed_output(item) is True


class TestMergeTools:
    """Tests for _merge_tools function."""

    def test_merge_no_conflicts(self) -> None:
        """Test merging client and server tools without conflicts."""
        client_tools: list[BaseModel] = [
            InputToolMCP(server_label="client-mcp", server_url="http://client"),
        ]
        server_tools: list[BaseModel] = [
            InputToolMCP(server_label="server-mcp", server_url="http://server"),
            InputToolFileSearch(type="file_search", vector_store_ids=["vs1"]),
        ]
        result = _merge_tools(client_tools, server_tools)
        assert len(result) == 3
        # Client tools come first
        assert result[0] == client_tools[0]
        assert result[1] == server_tools[0]
        assert result[2] == server_tools[1]

    def test_merge_mcp_label_conflict_raises_409(self) -> None:
        """Test that conflicting MCP server_labels raise a 409 error."""
        client_tools: list[BaseModel] = [
            InputToolMCP(server_label="shared-label", server_url="http://client"),
        ]
        server_tools: list[BaseModel] = [
            InputToolMCP(server_label="shared-label", server_url="http://server"),
        ]
        with pytest.raises(HTTPException) as exc_info:
            _merge_tools(client_tools, server_tools)
        assert exc_info.value.status_code == 409
        detail = exc_info.value.detail
        assert isinstance(detail, dict)
        assert "shared-label" in detail["cause"]

    def test_merge_file_search_conflict_raises_409(self) -> None:
        """Test that duplicate file_search tools raise a 409 error."""
        client_tools: list[BaseModel] = [
            InputToolFileSearch(type="file_search", vector_store_ids=["client-vs"]),
        ]
        server_tools: list[BaseModel] = [
            InputToolFileSearch(type="file_search", vector_store_ids=["server-vs"]),
        ]
        with pytest.raises(HTTPException) as exc_info:
            _merge_tools(client_tools, server_tools)
        assert exc_info.value.status_code == 409
        detail = exc_info.value.detail
        assert isinstance(detail, dict)
        assert "file_search" in detail["cause"]

    def test_merge_empty_server_tools(self) -> None:
        """Test merging when server has no tools."""
        client_tools: list[BaseModel] = [
            InputToolMCP(server_label="client-mcp", server_url="http://client"),
        ]
        result = _merge_tools(client_tools, [])
        assert len(result) == 1
        assert result[0] == client_tools[0]

    def test_merge_empty_client_tools(self) -> None:
        """Test merging when client has no tools."""
        server_tools: list[BaseModel] = [
            InputToolMCP(server_label="server-mcp", server_url="http://server"),
        ]
        result = _merge_tools([], server_tools)
        assert len(result) == 1
        assert result[0] == server_tools[0]

    def test_merge_client_mcp_does_not_conflict_with_different_server_mcp(
        self,
    ) -> None:
        """Test client MCP with different label does not conflict with server MCP."""
        client_tools: list[BaseModel] = [
            InputToolMCP(server_label="client-a", server_url="http://a"),
            InputToolMCP(server_label="client-b", server_url="http://b"),
        ]
        server_tools: list[BaseModel] = [
            InputToolMCP(server_label="server-c", server_url="http://c"),
        ]
        result = _merge_tools(client_tools, server_tools)
        assert len(result) == 3


class TestResolveToolChoiceMerge:
    """Tests for resolve_client_tool_choice with server-tool merging."""

    @pytest.mark.asyncio
    async def test_none_mode_skips_server_tools(self, mocker: MockerFixture) -> None:
        """Honor mode none before loading server tools."""
        prepare = mocker.patch("utils.responses.prepare_tools")

        assert await resolve_client_tool_choice(None, ToolChoiceMode.none, "tok") == (
            None,
            None,
        )
        prepare.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("allowlisted_type", ["file_search", "web_search"])
    async def test_allowlist_filters_merged_tools(
        self, allowlisted_type: str, mocker: MockerFixture
    ) -> None:
        """Apply the requested mode after merging, clearing it if no tools match."""
        mock_config = mocker.Mock(mcp_servers=[])
        mock_config.configuration.rag.byok.stores = []
        mocker.patch("utils.responses.configuration", mock_config)
        server_tool = InputToolFileSearch(vector_store_ids=["vs-1"])
        mocker.patch("utils.responses.prepare_tools", return_value=[server_tool])
        client_tool = InputToolFunction(name="lookup", parameters={"type": "object"})
        choice = OpenAIResponseInputToolChoiceAllowedTools(
            mode="required", tools=[{"type": allowlisted_type}]
        )

        result = await resolve_client_tool_choice([client_tool], choice, "tok")

        assert result == (
            ([server_tool], ToolChoiceMode.required)
            if allowlisted_type == "file_search"
            else (None, None)
        )

    @pytest.mark.asyncio
    async def test_client_tools_without_merge_header(
        self, mocker: MockerFixture
    ) -> None:
        """Test client tools used as-is without merge header."""
        mock_config = mocker.Mock()
        mock_config.configuration.rag.byok.stores = []
        mock_config.mcp_servers = []
        mocker.patch("utils.responses.configuration", mock_config)

        client_tool = InputToolMCP(server_label="my-tool", server_url="http://tool")
        tools, tool_choice = await resolve_tool_choice(
            tools=[client_tool],
            tool_choice=None,
            token="tok",
        )
        assert tools is not None
        assert len(tools) == 1
        assert tool_choice == "auto"

    @pytest.mark.asyncio
    async def test_client_tools_with_merge_header(self, mocker: MockerFixture) -> None:
        """Test client tools merged with server tools when header is set."""
        mock_config = mocker.Mock()
        mock_config.configuration.rag.byok.stores = []
        mock_config.mcp_servers = []
        mocker.patch("utils.responses.configuration", mock_config)

        server_mcp = InputToolMCP(
            server_label="server-tool", server_url="http://server"
        )
        mocker.patch(
            "utils.responses.prepare_tools",
            new=mocker.AsyncMock(return_value=[server_mcp]),
        )

        client_tool = InputToolMCP(
            server_label="client-tool", server_url="http://client"
        )
        tools, tool_choice = await resolve_client_tool_choice(
            tools=[client_tool],
            tool_choice=None,
            token="tok",
        )
        assert tools is not None
        assert len(tools) == 2
        assert tool_choice == "auto"

    @pytest.mark.asyncio
    async def test_merge_header_conflict_raises_409(
        self, mocker: MockerFixture
    ) -> None:
        """Test 409 when merge header is set and tools conflict."""
        mock_config = mocker.Mock()
        mock_config.configuration.rag.byok.stores = []
        mock_config.mcp_servers = []
        mocker.patch("utils.responses.configuration", mock_config)

        conflicting_server = InputToolMCP(
            server_label="same-label", server_url="http://server"
        )
        mocker.patch(
            "utils.responses.prepare_tools",
            new=mocker.AsyncMock(return_value=[conflicting_server]),
        )

        client_tool = InputToolMCP(
            server_label="same-label", server_url="http://client"
        )
        with pytest.raises(HTTPException) as exc_info:
            await resolve_client_tool_choice(
                tools=[client_tool],
                tool_choice=None,
                token="tok",
            )
        assert exc_info.value.status_code == 409

    @pytest.mark.asyncio
    async def test_no_tools_uses_prepare_tools(self, mocker: MockerFixture) -> None:
        """Test that no client tools falls through to prepare_tools."""
        server_tool = InputToolFileSearch(type="file_search", vector_store_ids=["vs1"])
        mock_prepare = mocker.AsyncMock(return_value=[server_tool])
        mocker.patch("utils.responses.prepare_tools", new=mock_prepare)

        tools, tool_choice = await resolve_client_tool_choice(
            tools=None,
            tool_choice=None,
            token="tok",
        )
        assert tools == [server_tool]
        assert tool_choice == ToolChoiceMode.auto
        mock_prepare.assert_awaited_once_with(
            vector_store_ids=None,
            no_tools=False,
            token="tok",
            mcp_headers=None,
            request_headers=None,
        )

    @pytest.mark.asyncio
    async def test_merge_header_no_server_tools_returns_client_only(
        self, mocker: MockerFixture
    ) -> None:
        """Test merge header with no server tools returns client tools unchanged."""
        mock_config = mocker.Mock()
        mock_config.configuration.rag.byok.stores = []
        mock_config.mcp_servers = []
        mocker.patch("utils.responses.configuration", mock_config)
        mocker.patch(
            "utils.responses.prepare_tools",
            new=mocker.AsyncMock(return_value=None),
        )

        client_tool = InputToolMCP(
            server_label="client-tool", server_url="http://client"
        )
        tools, _ = await resolve_client_tool_choice(
            tools=[client_tool],
            tool_choice=None,
            token="tok",
        )
        assert tools is not None
        assert len(tools) == 1


class TestNormalizeVertexAIModelId:
    """Tests for normalize_vertex_ai_model_id function."""

    def test_normalizes_vertex_ai_model_id(self) -> None:
        """Test that Vertex AI model IDs are normalized correctly."""
        input_model = "publishers/google/models/gemini-2.5-flash"
        expected = "google/gemini-2.5-flash"
        assert normalize_vertex_ai_model_id(input_model) == expected

    def test_normalizes_vertex_ai_model_id_with_version(self) -> None:
        """Test normalization with versioned Vertex AI model ID."""
        input_model = "publishers/google/models/gemini-1.5-pro-001"
        expected = "google/gemini-1.5-pro-001"
        assert normalize_vertex_ai_model_id(input_model) == expected

    def test_preserves_non_vertex_ai_model_ids(self) -> None:
        """Test that non-Vertex AI model IDs are returned unchanged."""
        # Regular model IDs should pass through
        assert normalize_vertex_ai_model_id("gpt-4") == "gpt-4"
        assert normalize_vertex_ai_model_id("openai/gpt-4") == "openai/gpt-4"
        assert normalize_vertex_ai_model_id("watsonx/model") == "watsonx/model"

    def test_preserves_gemini_api_format(self) -> None:
        """Test that Gemini API format (models/...) is preserved."""
        # Gemini API format doesn't have the publishers prefix
        gemini_api_format = "models/gemini-2.5-flash"
        assert normalize_vertex_ai_model_id(gemini_api_format) == gemini_api_format
