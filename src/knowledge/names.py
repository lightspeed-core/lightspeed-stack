"""Names for runtime knowledge sources."""

from typing import Final

DYNAMIC_SOURCE_PREFIX: Final[str] = "dynamic-"
"""Prefix on every runtime vector-store source name."""


def dynamic_source_name(store_name: str) -> str:
    """Return the registry name for a runtime store.

    Args:
        store_name: Name from the vector-store create request.

    Returns:
        ``dynamic-`` plus ``store_name``, unchanged aside from the prefix.

    """
    return f"{DYNAMIC_SOURCE_PREFIX}{store_name}"
