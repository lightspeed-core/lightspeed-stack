"""Session ID utility functions."""

import uuid


def get_suid() -> str:
    """
    Generate a unique session ID (SUID) using UUID4.

    The value is a canonical RFC 4122 UUID (hex groups separated by
    hyphens) generated with uuid.uuid4().

    Returns:
        str: A UUID4 string suitable for use as a session identifier.

    """
    return str(uuid.uuid4())


def check_suid(suid: str) -> bool:
    """
    Check if given string is a proper session ID.

    Accepts standard RFC 4122 UUID strings, 48-character
    hexadecimal OGX IDs, or the same hex ID prefixed with
    "conv_". Non-string inputs are considered invalid.

    Returns True if the string is a valid UUID or an OGX conversation ID.

    Parameters:
    ----------
        suid (str): UUID value to validate — accepts a UUID string,
        or an OGX conversation ID (48-char hex, optionally with conv_ prefix).

    Notes:
    -----
        Validation accepts:
        1. Standard UUID format (e.g., '550e8400-e29b-41d4-a716-446655440000')
        2. 'conv_' prefix + standard UUID
        3. 48-character hex string (OGX format)
        4. 'conv_' prefix + 48-character hex string (53 chars total)

    """
    if not isinstance(suid, str):
        return False

    # Strip 'conv_' prefix if present
    hex_part = suid.removeprefix("conv_")

    # Check for 48-char hex string (OGX conversation ID format)
    if len(hex_part) == 48:
        try:
            int(hex_part, 16)
            return True
        except ValueError:
            return False

    # Check for standard UUID format (with or without conv_ prefix)
    try:
        uuid.UUID(hex_part)
        return True
    except (ValueError, TypeError):
        return False


def is_moderation_id(suid: str) -> bool:
    """Check if given string is a moderation ID.

    Returns True if the string starts with 'modr'.
    """
    return suid.startswith("modr")


def check_suid_prompt(suid: str) -> bool:
    """Check if given string is a prompt ID.

    Parameters:
        suid: Candidate string to validate.

    Returns:
        True if the string matches the prompt ID format; otherwise False.

    """
    prefix = "pmpt_"
    if not suid.startswith(prefix):
        return False
    hex_part = suid.removeprefix(prefix)
    if len(hex_part) != 48:
        return False
    try:
        int(hex_part, 16)
    except ValueError:
        return False
    return True
