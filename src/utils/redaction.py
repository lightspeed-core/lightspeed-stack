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


def _redact_mapping(mapping: dict[Any, Any]) -> dict[Any, Any]:
    """Return a copy of mapping with <shell_history> blocks redacted in keys and values.

    Keys that redaction leaves unchanged are kept exactly and take priority.
    Each redacted key uses its redacted text if no other key has it already;
    otherwise it gets the first free name of the form "<redacted> (2)",
    "<redacted> (3)", and so on, assigned in iteration order. No entries
    are dropped and the original key order is preserved.

    Args:
        mapping: The dict to redact.

    Returns:
        A new dict with redacted keys and recursively redacted values.

    """
    redacted_keys: dict[str, str] = {}
    for key in mapping:
        if isinstance(key, str):
            redacted = _redact_shell_history_text(key)
            if redacted != key:
                redacted_keys[key] = redacted
    taken = {key for key in mapping if key not in redacted_keys}
    new_keys: dict[Any, Any] = {}
    for key, redacted in redacted_keys.items():
        candidate = redacted
        suffix = 2
        while candidate in taken:
            candidate = f"{redacted} ({suffix})"
            suffix += 1
        taken.add(candidate)
        new_keys[key] = candidate
    return {
        new_keys.get(key, key): redact_shell_history(item)
        for key, item in mapping.items()
    }


def redact_shell_history(value: Any) -> Any:
    """Return a copy of value with all <shell_history> blocks redacted.

    Strings are redacted; dicts (both string keys and values) and lists are
    processed recursively. Other values are returned unchanged. See
    _redact_mapping for how keys that collide after redaction are named.

    Args:
        value: The event payload or a value within it.

    Returns:
        The value with every <shell_history> block replaced by a placeholder.

    """
    if isinstance(value, str):
        return _redact_shell_history_text(value)
    if isinstance(value, dict):
        return _redact_mapping(value)
    if isinstance(value, list):
        return [redact_shell_history(item) for item in value]
    return value
