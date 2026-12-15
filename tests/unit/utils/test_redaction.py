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


REDACTED = "<shell_history>[REDACTED]</shell_history>"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(
            {"<shell_history>export TOKEN=s3cret</shell_history>": "x"},
            {REDACTED: "x"},
            id="key_redacted",
        ),
        pytest.param(
            {
                "cmd <shell_history>ls</shell_history>": "<shell_history>y</shell_history>"
            },
            {f"cmd {REDACTED}": REDACTED},
            id="key_and_value_redacted",
        ),
        pytest.param(
            {"name": "a", "a </shell_history> b": "b", 1: "c"},
            {"name": "a", "a </shell_history> b": "b", 1: "c"},
            id="ordinary_keys_unchanged",
        ),
        pytest.param(
            {
                "<shell_history>one</shell_history>": 1,
                "<shell_history>two</shell_history>": 2,
                "<shell_history>three</shell_history>": 3,
            },
            {REDACTED: 1, f"{REDACTED} (2)": 2, f"{REDACTED} (3)": 3},
            id="redacted_keys_collide",
        ),
        pytest.param(
            {"<shell_history>secret</shell_history>": 1, REDACTED: 2},
            {f"{REDACTED} (2)": 1, REDACTED: 2},
            id="ordinary_key_wins_collision",
        ),
        pytest.param(
            {
                "<shell_history>one</shell_history>": 1,
                f"{REDACTED} (2)": 2,
                "<shell_history>two</shell_history>": 3,
            },
            {REDACTED: 1, f"{REDACTED} (2)": 2, f"{REDACTED} (3)": 3},
            id="suffix_skips_ordinary_key",
        ),
        pytest.param(
            {"outer": [{"<shell_history>s3cret</shell_history>": {"k": "v"}}]},
            {"outer": [{REDACTED: {"k": "v"}}]},
            id="nested_key_redacted",
        ),
    ],
)
def test_redact_shell_history_keys(value: Any, expected: Any) -> None:
    """Test mapping keys are redacted and post-redaction collisions keep all entries."""
    result = redact_shell_history(value)
    assert result == expected
    assert list(_flatten_keys(result)) == list(_flatten_keys(expected))


def _flatten_keys(value: Any) -> list[Any]:
    """Return every mapping key in value, in iteration order."""
    if isinstance(value, dict):
        keys: list[Any] = []
        for key, item in value.items():
            keys.append(key)
            keys.extend(_flatten_keys(item))
        return keys
    if isinstance(value, list):
        return [key for item in value for key in _flatten_keys(item)]
    return []
