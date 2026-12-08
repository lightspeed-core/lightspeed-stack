"""Simple tests for Responses items to agent message history mapping."""

import json

from pydantic_ai.messages import (
    INTERRUPTED_TOOL_RETURN_CONTENT,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from responses.models.content import InputTextPart, RefusalPart
from responses.models.items import (
    FileSearchToolCall,
    FunctionToolCallOutput,
    McpApprovalRequest,
    McpCall,
    McpListTools,
    ReasoningContent,
    ReasoningItem,
    ReasoningSummary,
    ResponseMessage,
)
from responses.projector.classify import KNOWLEDGE_TOOL_NAME
from responses.prompt.messages import messages_from_items
from tests.unit.responses.prompt.helpers import developer, system, user


def test_orphan_function_output_is_skipped() -> None:
    """Client output without a matching call id does not appear in history."""
    assert not messages_from_items(
        [FunctionToolCallOutput(call_id="orphan", output="lost")]
    )


def test_empty_reasoning_item_is_skipped() -> None:
    """Reasoning with no text does not create a message."""
    assert not messages_from_items([ReasoningItem(id="rsn_0", summary=[])])


def test_assistant_string_and_refusal_content() -> None:
    """Assistant plain text and refusal parts map to model response text."""
    plain = messages_from_items(
        [ResponseMessage(role="assistant", content="plain reply")]
    )
    assert isinstance(plain[0], ModelResponse)
    assert plain[0].parts[0] == TextPart(content="plain reply")

    input_text = messages_from_items(
        [
            ResponseMessage(
                role="assistant",
                content=[InputTextPart(text="input_text reply")],
            )
        ]
    )
    assert input_text[0].parts[0] == TextPart(content="input_text reply")

    refused = messages_from_items(
        [
            ResponseMessage(
                role="assistant",
                content=[RefusalPart(refusal="policy block")],
            )
        ]
    )
    assert refused[0].parts[0] == TextPart(content="policy block")

    empty = messages_from_items([ResponseMessage(role="assistant", content="")])
    assert len(empty) == 1
    assert isinstance(empty[0], ModelResponse)
    assert empty[0].parts == []


def test_system_and_developer_both_map_to_system_prompts() -> None:
    """System and developer roles become system prompt parts with plain content."""
    messages = messages_from_items([system("rules"), developer("internal")])
    assert len(messages) == 2
    first, second = messages[0], messages[1]
    assert isinstance(first, ModelRequest)
    assert isinstance(second, ModelRequest)
    assert isinstance(first.parts[0], SystemPromptPart)
    assert first.parts[0].content == "rules"
    assert isinstance(second.parts[0], SystemPromptPart)
    assert second.parts[0].content == "internal"
    assert "[developer]" not in second.parts[0].content


def test_file_search_with_none_results_pairs_empty_return() -> None:
    """File search with results=None pairs call and empty return for PAI."""
    messages = messages_from_items(
        [
            FileSearchToolCall(
                id="fs_0",
                queries=["q"],
                status="completed",
                results=None,
            )
        ]
    )
    assert len(messages) == 2
    assert isinstance(messages[0], ModelResponse)
    part = messages[0].parts[0]
    assert isinstance(part, ToolCallPart)
    assert part.tool_name == KNOWLEDGE_TOOL_NAME
    assert part.tool_call_id == "fs_0"
    assert isinstance(part.args, str)
    arguments = json.loads(part.args)
    assert arguments["queries"] == ["q"]
    assert arguments["query"] == "q"
    assert isinstance(messages[1], ModelRequest)
    return_part = messages[1].parts[0]
    assert isinstance(return_part, ToolReturnPart)
    assert return_part.tool_call_id == "fs_0"
    assert return_part.outcome == "success"
    assert return_part.content == []


def test_file_search_failed_status_maps_return_outcome() -> None:
    """File search return outcome follows the call status."""
    messages = messages_from_items(
        [
            FileSearchToolCall(
                id="fs_fail",
                queries=["missing"],
                status="failed",
                results=[],
            )
        ]
    )
    assert len(messages) == 2
    assert isinstance(messages[1], ModelRequest)
    return_part = messages[1].parts[0]
    assert isinstance(return_part, ToolReturnPart)
    assert return_part.outcome == "failed"
    assert return_part.content == []


def test_mcp_call_error_becomes_tool_return() -> None:
    """MCP calls with only an error still pair call and return in history."""
    messages = messages_from_items(
        [
            McpCall(
                id="mcp_err",
                name="find",
                server_label="jira",
                arguments="{}",
                error="gateway timeout",
            )
        ]
    )
    assert len(messages) == 2
    assert isinstance(messages[0], ModelResponse)
    assert isinstance(messages[1], ModelRequest)
    call = messages[0].parts[0]
    assert isinstance(call, ToolCallPart)
    assert call.tool_call_id == "mcp_err"
    return_part = messages[1].parts[0]
    assert isinstance(return_part, ToolReturnPart)
    assert return_part.tool_name == "mcp__jira__find"
    assert return_part.content == "gateway timeout"
    assert return_part.outcome == "failed"


def test_mcp_call_without_output_or_error_is_interrupted() -> None:
    """MCP calls with neither output nor error pair an interrupted return."""
    messages = messages_from_items(
        [
            McpCall(
                id="mcp_open",
                name="find",
                server_label="jira",
                arguments="{}",
            ),
            user("continue"),
        ]
    )
    assert len(messages) == 3
    assert isinstance(messages[0], ModelResponse)
    assert isinstance(messages[1], ModelRequest)
    call = messages[0].parts[0]
    assert isinstance(call, ToolCallPart)
    assert call.tool_call_id == "mcp_open"
    return_part = messages[1].parts[0]
    assert isinstance(return_part, ToolReturnPart)
    assert return_part.tool_name == "mcp__jira__find"
    assert return_part.tool_call_id == "mcp_open"
    assert return_part.outcome == "interrupted"
    assert return_part.content == INTERRUPTED_TOOL_RETURN_CONTENT
    assert isinstance(messages[2], ModelRequest)
    assert isinstance(messages[2].parts[0], UserPromptPart)
    assert messages[2].parts[0].content == "continue"


def test_mcp_list_tools_and_approval_items_are_skipped() -> None:
    """MCP list-tools and approval metadata do not become model messages."""
    messages = messages_from_items(
        [
            McpListTools(id="mtl_1", server_label="jira", tools=[]),
            McpApprovalRequest(
                id="apr_1", name="find", server_label="jira", arguments="{}"
            ),
        ]
    )
    assert not messages


def test_reasoning_summary_and_content_combine() -> None:
    """Reasoning summary and content blocks merge into one thinking part."""
    messages = messages_from_items(
        [
            ReasoningItem(
                id="rsn_2",
                summary=[ReasoningSummary(text="outline")],
                content=[ReasoningContent(text="step two")],
            )
        ]
    )
    assert len(messages) == 1
    assert isinstance(messages[0], ModelResponse)
    assert isinstance(messages[0].parts[0], ThinkingPart)
    assert messages[0].parts[0].content == "outline\n\nstep two"
