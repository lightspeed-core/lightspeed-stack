"""Validate client prompt identifiers for the Prompts API."""

from log import get_logger
from prompts.exceptions import InvalidPromptIdError
from utils.suid import check_suid

logger = get_logger(__name__)

_PROMPT_ID_PREFIX = "pmpt_"


def validate_prompt_id(prompt_id: str) -> None:
    """Reject prompt ids that are not valid prompt identifiers.

    Parameters:
        prompt_id: Value from a path parameter.

    Raises:
        InvalidPromptIdError: The id format is not accepted.

    """
    suffix = prompt_id.removeprefix(_PROMPT_ID_PREFIX)
    if not prompt_id.startswith(_PROMPT_ID_PREFIX) or not check_suid(suffix):
        logger.error("Invalid prompt ID format: %s", prompt_id)
        raise InvalidPromptIdError(prompt_id)
