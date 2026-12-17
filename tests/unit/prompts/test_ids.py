"""Tests for prompt identifier validation."""

from uuid import uuid4

import pytest
from pytest_mock import MockerFixture

from prompts.exceptions import InvalidPromptIdError
from prompts.ids import validate_prompt_id

VALID_PROMPT_ID = "pmpt_5c76d7f7c633ef97477adeb2f642150d8d08e8a6526e9909"
INVALID_PROMPT_ID = "not_a_prompt_id"


def test_validate_prompt_id_accepts_pmpt_hex() -> None:
    """Prompt ids in pmpt_ + 48 hex form are accepted."""
    validate_prompt_id(VALID_PROMPT_ID)


def test_validate_prompt_id_accepts_pmpt_uuid() -> None:
    """Prompt ids in pmpt_ + UUID form are accepted."""
    validate_prompt_id(f"pmpt_{uuid4()}")


def test_validate_prompt_id_rejects_invalid(mocker: MockerFixture) -> None:
    """Invalid ids raise InvalidPromptIdError."""
    mocker.patch("prompts.ids.check_suid", return_value=False)
    with pytest.raises(InvalidPromptIdError) as exc_info:
        validate_prompt_id(INVALID_PROMPT_ID)
    assert exc_info.value.prompt_id == INVALID_PROMPT_ID
