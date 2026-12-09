"""Redaction helpers for client-supplied content that must not be stored or exported."""

import re
from typing import Any, Final

# Shell history blocks sent by clients (e.g. Goose) must never reach Splunk
# or be persisted to the database or conversation cache.
# Matches an opening (group 1 empty) or closing (group 1 "/") tag.
_SHELL_HISTORY_TAG_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"<(/?)shell_history>", re.IGNORECASE
)
_SHELL_HISTORY_REPLACEMENT: Final[str] = "<shell_history>[REDACTED]</shell_history>"


def _redact_shell_history_text(text: str) -> str:
    """Return text with every top-level <shell_history> block redacted.

    Tags are matched by nesting depth, so a nested opening tag extends the
    block until its matching closing tag. An unclosed block is redacted to
    the end of the string. A closing tag outside any block is kept as-is.

    Args:
        text: The string to redact.

    Returns:
        The string with each outermost block replaced by a placeholder.

    """
    parts: list[str] = []
    depth = 0
    kept_from = 0
    for tag in _SHELL_HISTORY_TAG_PATTERN.finditer(text):
        is_closing = tag.group(1) == "/"
        if depth == 0:
            if is_closing:
                continue
            parts.append(text[kept_from : tag.start()])
            depth = 1
        elif is_closing:
            depth -= 1
            if depth == 0:
                parts.append(_SHELL_HISTORY_REPLACEMENT)
                kept_from = tag.end()
        else:
            depth += 1
    if depth > 0:
        parts.append(_SHELL_HISTORY_REPLACEMENT)
    else:
        parts.append(text[kept_from:])
    return "".join(parts)


def redact_shell_history(value: Any) -> Any:
    """Return a copy of value with all <shell_history> blocks redacted.

    Strings are redacted; dicts and lists are processed recursively. Other
    values are returned unchanged.

    Args:
        value: The event payload or a value within it.

    Returns:
        The value with every <shell_history> block replaced by a placeholder.

    """
    if isinstance(value, str):
        return _redact_shell_history_text(value)
    if isinstance(value, dict):
        return {key: redact_shell_history(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_shell_history(item) for item in value]
    return value
