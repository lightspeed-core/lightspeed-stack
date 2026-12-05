"""Unit tests for ResponsePrompt.version."""

import pytest
from pydantic import ValidationError

from responses.models import ResponsePrompt


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"id": "pmpt_x", "version": 2}, 2),
        ({"id": "pmpt_x", "version": "2"}, 2),
        ({"id": "pmpt_x", "version": "latest"}, None),
        ({"id": "pmpt_x"}, None),
    ],
)
def test_version_coercion(payload: dict[str, object], expected: int | None) -> None:
    """Accept integers, coerce numeric strings, and treat invalid strings as omitted."""
    prompt = ResponsePrompt.model_validate(payload)
    assert prompt.version == expected


def test_version_must_be_positive() -> None:
    """Reject versions below 1."""
    with pytest.raises(ValidationError):
        ResponsePrompt(id="pmpt_x", version=0)
