"""Unit tests for redaction helpers."""

from typing import Any

import pytest

from utils.redaction import redact_shell_history


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param("no history", "no history", id="no_block"),
        pytest.param(
            "a <shell_history>ls\ncat ~/.ssh/id_rsa</shell_history> b",
            "a <shell_history>[REDACTED]</shell_history> b",
            id="multiline_block",
        ),
        pytest.param(
            "<shell_history>x</shell_history> mid <shell_history>y</shell_history>",
            "<shell_history>[REDACTED]</shell_history> mid "
            "<shell_history>[REDACTED]</shell_history>",
            id="multiple_blocks",
        ),
        pytest.param(
            "a <SHELL_HISTORY>x</SHELL_HISTORY>",
            "a <shell_history>[REDACTED]</shell_history>",
            id="case_insensitive",
        ),
        pytest.param(
            "a <shell_history>truncated secret",
            "a <shell_history>[REDACTED]</shell_history>",
            id="unclosed_block",
        ),
        pytest.param(
            "<shell_history>echo <shell_history>x</shell_history>\n"
            "export TOKEN=s3cret</shell_history> after",
            "<shell_history>[REDACTED]</shell_history> after",
            id="nested_tags",
        ),
        pytest.param(
            "a <shell_history>echo <shell_history>x</shell_history>\nexport TOKEN=s3cret",
            "a <shell_history>[REDACTED]</shell_history>",
            id="nested_tags_unclosed",
        ),
        pytest.param(
            "a </shell_history> b <shell_history>x</shell_history> c",
            "a </shell_history> b <shell_history>[REDACTED]</shell_history> c",
            id="stray_closing_tag",
        ),
        pytest.param(
            {"tool_results": [{"content": "<shell_history>x</shell_history>"}], "n": 1},
            {
                "tool_results": [
                    {"content": "<shell_history>[REDACTED]</shell_history>"}
                ],
                "n": 1,
            },
            id="nested",
        ),
    ],
)
def test_redact_shell_history(value: Any, expected: Any) -> None:
    """Test redact_shell_history replaces every <shell_history> block."""
    assert redact_shell_history(value) == expected
