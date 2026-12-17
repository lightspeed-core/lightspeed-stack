"""Complex scenarios: full input to agent run arguments (prompt, history, deferred).

Isolated content and per-item history rules are covered in test_content.py and
test_messages.py. Here we only assert the end-to-end contract those pieces compose.
"""

from pydantic_ai.exceptions import ToolFailed

from responses.models.content import InputImagePart, InputTextPart
from responses.models.items import (
    FileSearchToolCall,
    FileSearchToolCallResult,
    FunctionToolCallOutput,
    McpCall,
    ReasoningItem,
    ReasoningSummary,
    ResponseItem,
)
from responses.prompt import run_input_from_response_input
from tests.unit.responses.prompt.helpers import (
    assistant,
    deferred_payload,
    function_call,
    function_output,
    tool_returns,
    user,
    user_texts_in_history,
)


def test_trailing_user_is_prompt_and_not_in_history() -> None:
    """Last user message is prompt only; earlier users remain in history."""
    run_input = run_input_from_response_input(
        [user("first"), assistant("middle"), user("current")]
    )
    assert run_input.prompt == "current"
    assert "current" not in user_texts_in_history(run_input)
    assert "first" in user_texts_in_history(run_input)
    assert run_input.deferred_tool_results is None


def test_empty_prompt_when_last_item_is_not_user() -> None:
    """Non-user tail means resume with history and no new user prompt."""
    run_input = run_input_from_response_input([user("asked"), assistant("answered")])
    assert run_input.prompt is None
    assert run_input.deferred_tool_results is None
    assert user_texts_in_history(run_input) == ["asked"]


def test_run_input_does_not_mutate_caller_item_list() -> None:
    """Translation must not modify the caller item list."""
    items: list[ResponseItem] = [user("first"), user("last")]
    run_input_from_response_input(items)
    assert len(items) == 2
    run_input = run_input_from_response_input(items)
    assert run_input.prompt == "last"
    assert user_texts_in_history(run_input) == ["first"]


def test_pending_client_output_is_deferred_not_history() -> None:
    """Client results before the model continues are deferred only."""
    run_input = run_input_from_response_input(
        [
            user("go"),
            function_call("c1", "ext", arguments="{}"),
            function_output("c1", "client result"),
        ]
    )
    assert run_input.prompt is None
    assert deferred_payload(run_input, "c1") == "client result"
    assert tool_returns(run_input) == []


def test_new_user_with_pending_output_sets_prompt_and_keeps_deferred() -> None:
    """A new user turn is the prompt while client results stay deferred."""
    run_input = run_input_from_response_input(
        [
            user("go"),
            function_call("c1", "ext", arguments="{}"),
            function_output("c1", "client result"),
            user("format as json"),
        ]
    )
    assert run_input.prompt == "format as json"
    assert deferred_payload(run_input, "c1") == "client result"
    assert tool_returns(run_input) == []


def test_deferred_multimodal_client_output_is_structured() -> None:
    """Deferred client output keeps multimodal bodies (not flattened to text)."""
    run_input = run_input_from_response_input(
        [
            user("go"),
            function_call("c1", "ext", arguments="{}"),
            FunctionToolCallOutput(
                call_id="c1",
                output=[
                    InputTextPart(text="see"),
                    InputImagePart(image_url="https://example.com/shot.png"),
                ],
            ),
        ]
    )
    assert run_input.prompt is None
    payload = deferred_payload(run_input, "c1")
    assert isinstance(payload, list)
    assert len(payload) == 2
    assert tool_returns(run_input) == []


def test_earlier_function_output_stays_in_history_after_later_call() -> None:
    """A later function call consumed the earlier output; only the tail defers."""
    run_input = run_input_from_response_input(
        [
            function_call("c1", "a", arguments="{}"),
            function_output("c1", "first"),
            user("next"),
            function_call("c2", "b", arguments="{}"),
            function_output("c2", "second"),
        ]
    )
    assert run_input.prompt is None
    assert user_texts_in_history(run_input) == ["next"]
    assert deferred_payload(run_input, "c2") == "second"
    assert run_input.deferred_tool_results is not None
    assert "c1" not in run_input.deferred_tool_results.calls
    historical_ids = [part.tool_call_id for part in tool_returns(run_input)]
    assert historical_ids == ["c1"]


def test_client_output_after_assistant_is_history() -> None:
    """After the model continues, client results belong in history."""
    run_input = run_input_from_response_input(
        [
            user("go"),
            function_call("c1", "ext", arguments="{}"),
            function_output("c1", "client result"),
            assistant("noted"),
            user("next"),
        ]
    )
    assert run_input.prompt == "next"
    assert run_input.deferred_tool_results is None
    returns = tool_returns(run_input)
    assert len(returns) == 1
    assert returns[0].tool_call_id == "c1"
    assert returns[0].content == "client result"
    assert returns[0].outcome == "success"


def test_only_tail_client_outputs_are_deferred_after_mix() -> None:
    """Only client results still waiting on the model are deferred."""
    run_input = run_input_from_response_input(
        [
            user("start"),
            function_call("c1", "a", arguments="{}"),
            function_output("c1", "one"),
            assistant("mid"),
            function_call("c2", "b", arguments="{}"),
            function_output("c2", "two"),
            user("end"),
        ]
    )
    assert run_input.prompt == "end"
    assert deferred_payload(run_input, "c2") == "two"
    historical_ids = [part.tool_call_id for part in tool_returns(run_input)]
    assert historical_ids == ["c1"]


def test_in_loop_mcp_continues_model_turn() -> None:
    """After in-loop MCP, later client outputs defer; earlier ones stay in history."""
    run_input = run_input_from_response_input(
        [
            user("start"),
            function_call("c1", "a", arguments="{}"),
            function_output("c1", "one"),
            McpCall(
                id="mcp_1",
                name="find",
                server_label="jira",
                arguments="{}",
                output='{"ok": true}',
            ),
            function_call("c2", "b", arguments="{}"),
            function_output("c2", "two"),
            user("end"),
        ]
    )
    assert run_input.prompt == "end"
    assert deferred_payload(run_input, "c2") == "two"
    assert [part.tool_call_id for part in tool_returns(run_input)] == ["c1", "mcp_1"]


def test_in_loop_file_search_continues_model_turn() -> None:
    """After in-loop file search, later client outputs defer."""
    run_input = run_input_from_response_input(
        [
            user("start"),
            function_call("c1", "a", arguments="{}"),
            function_output("c1", "before search"),
            FileSearchToolCall(
                id="fs",
                queries=["docs"],
                status="completed",
                results=[
                    FileSearchToolCallResult(
                        file_id="d1",
                        filename="doc",
                        text="chunk",
                    )
                ],
            ),
            function_call("c2", "b", arguments="{}"),
            FunctionToolCallOutput(call_id="c2", output="after search"),
            user("end"),
        ]
    )
    assert run_input.prompt == "end"
    assert deferred_payload(run_input, "c2") == "after search"
    historical_ids = [part.tool_call_id for part in tool_returns(run_input)]
    assert historical_ids == ["c1", "fs"]


def test_in_loop_reasoning_continues_model_turn() -> None:
    """After in-loop reasoning, later client outputs defer."""
    run_input = run_input_from_response_input(
        [
            user("start"),
            function_call("c1", "a", arguments="{}"),
            function_output("c1", "settled"),
            ReasoningItem(
                id="rsn",
                summary=[ReasoningSummary(text="thinking")],
            ),
            function_call("c2", "b", arguments="{}"),
            FunctionToolCallOutput(call_id="c2", output="pending"),
            user("finish"),
        ]
    )
    assert run_input.prompt == "finish"
    assert deferred_payload(run_input, "c2") == "pending"
    assert [part.tool_call_id for part in tool_returns(run_input)] == ["c1"]


def test_parallel_pending_outputs_defer_without_history_returns() -> None:
    """Parallel client outputs before continuation are all deferred."""
    run_input = run_input_from_response_input(
        [
            user("go"),
            function_call("c1", "a", arguments="{}"),
            function_call("c2", "b", arguments="{}"),
            function_output("c1", "first"),
            function_output("c2", "denied", status="failed"),
        ]
    )
    assert run_input.prompt is None
    assert deferred_payload(run_input, "c1") == "first"
    assert deferred_payload(run_input, "c2") == "denied"
    assert tool_returns(run_input) == []
    assert run_input.deferred_tool_results is not None
    failed = run_input.deferred_tool_results.calls["c2"]
    assert isinstance(failed, ToolFailed)


def test_parallel_completed_outputs_coalesce_in_history() -> None:
    """After continuation, parallel client call/output pairs stay in history."""
    run_input = run_input_from_response_input(
        [
            user("go"),
            function_call("c1", "a", arguments="{}"),
            function_call("c2", "b", arguments="{}"),
            function_output("c1", "ra"),
            function_output("c2", "rb"),
            assistant("done"),
            user("next"),
        ]
    )
    assert run_input.prompt == "next"
    assert run_input.deferred_tool_results is None
    contents = [part.content for part in tool_returns(run_input)]
    assert contents == ["ra", "rb"]


def test_historical_failed_and_incomplete_outcomes() -> None:
    """Completed client outputs keep status-derived outcomes in history."""
    failed_run = run_input_from_response_input(
        [
            user("go"),
            function_call("c1", "a", arguments="{}"),
            function_output("c1", "denied", status="failed"),
            assistant("ok"),
            user("next"),
        ]
    )
    assert failed_run.prompt == "next"
    assert tool_returns(failed_run)[0].outcome == "failed"

    incomplete_run = run_input_from_response_input(
        [
            user("go"),
            function_call("c1", "a", arguments="{}"),
            function_output("c1", "halted", status="incomplete"),
            assistant("ok"),
            user("next"),
        ]
    )
    assert tool_returns(incomplete_run)[0].outcome == "interrupted"


def test_deferred_incomplete_without_body_uses_default_message() -> None:
    """Pending incomplete client output uses the standard incomplete message."""
    run_input = run_input_from_response_input(
        [
            user("go"),
            function_call("c1", "a", arguments="{}"),
            function_output("c1", "", status="incomplete"),
        ]
    )
    assert run_input.prompt is None
    assert deferred_payload(run_input, "c1") == "Tool call incomplete."


def test_in_loop_tools_stay_in_history_when_user_continues() -> None:
    """File search and MCP activity remain in history for the next user turn."""
    run_input = run_input_from_response_input(
        [
            user("search"),
            FileSearchToolCall(
                id="fs_1",
                queries=["restart sshd"],
                status="completed",
                results=[
                    FileSearchToolCallResult(
                        file_id="doc-1",
                        filename="sshd.service",
                        text="systemctl restart sshd",
                    )
                ],
            ),
            McpCall(
                id="mcp_1",
                name="find",
                server_label="jira",
                arguments="{}",
                output='{"issues": []}',
            ),
            user("summarize"),
        ]
    )
    assert run_input.prompt == "summarize"
    assert run_input.deferred_tool_results is None
    return_ids = [part.tool_call_id for part in tool_returns(run_input)]
    assert return_ids == ["fs_1", "mcp_1"]


def test_empty_input_yields_empty_run_arguments() -> None:
    """An empty item list has no prompt, history, or deferred results."""
    run_input = run_input_from_response_input([])
    assert run_input.prompt is None
    assert not run_input.message_history
    assert run_input.deferred_tool_results is None
