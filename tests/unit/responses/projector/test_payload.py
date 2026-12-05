"""Unit tests for argument serialization helpers."""

from pydantic_ai.messages import RetryPromptPart, ToolReturnPart

from responses.projector.payload import streamed_arguments_delta, tool_close_status


def test_streamed_arguments_delta_from_empty_string() -> None:
    """Unstarted arguments use an empty baseline."""
    assert streamed_arguments_delta("", '{"city": "Boston"}') == '{"city": "Boston"}'


def test_streamed_arguments_delta_extends_nonempty_json() -> None:
    """Appends only the suffix after a streamed object opener."""
    assert streamed_arguments_delta("{}", "{} ") == " "


def test_streamed_arguments_delta_non_extension_returns_empty() -> None:
    """Unrelated current JSON does not emit a bogus delta."""
    assert streamed_arguments_delta('{"a":1}', '{"b":2}') == ""


def test_tool_close_status() -> None:
    """Interrupted cancel is incomplete; failures stay failed."""
    ok = ToolReturnPart(tool_name="t", content="ok", tool_call_id="c1")
    interrupted = ToolReturnPart(
        tool_name="t", content="stopped", tool_call_id="c1", outcome="interrupted"
    )
    failed = ToolReturnPart(
        tool_name="t", content="err", tool_call_id="c1", outcome="failed"
    )
    denied = ToolReturnPart(
        tool_name="t", content="no", tool_call_id="c1", outcome="denied"
    )
    retry = RetryPromptPart(content="bad args", tool_name="t", tool_call_id="c1")
    assert tool_close_status(ok) == "completed"
    assert tool_close_status(interrupted) == "incomplete"
    assert tool_close_status(failed) == "failed"
    assert tool_close_status(denied) == "failed"
    assert tool_close_status(retry) == "failed"
