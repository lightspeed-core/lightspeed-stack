"""Tests for AG-UI HTTP exception mappings."""

import pytest

from agui.errors import (
    AGUIError,
    RunIdConflictError,
    RunThreadMismatchError,
    ServerModeUnavailableError,
)
from app.exceptions.mappings.agui import AGUI_HTTP_MAPPINGS
from models.api.responses.error import ConflictResponse, UnprocessableEntityResponse
from models.api.responses.error.bases import AbstractErrorResponse
from tests.unit.app.exceptions.helpers import RESPONSE_ID, http_request

THREAD_ID = "123e4567-e89b-12d3-a456-426614174000"
MISMATCH = RunThreadMismatchError(THREAD_ID, RESPONSE_ID, "parent is not the tip")


@pytest.mark.parametrize(
    ("exc", "expected", "status_code"),
    [
        (
            ServerModeUnavailableError(),
            UnprocessableEntityResponse.server_mode_unavailable(),
            422,
        ),
        (RunIdConflictError(RESPONSE_ID), ConflictResponse.run_id(RESPONSE_ID), 409),
        (MISMATCH, ConflictResponse.run_thread(str(MISMATCH)), 409),
    ],
    ids=["server_mode_unavailable", "run_id_conflict", "run_thread_mismatch"],
)
def test_mapping_matches_api_contract(
    exc: AGUIError, expected: AbstractErrorResponse, status_code: int
) -> None:
    """Each mapped exception rebuilds the matching OpenAPI error model."""
    actual = AGUI_HTTP_MAPPINGS[type(exc)](http_request("POST"), exc)
    assert actual.model_dump() == expected.model_dump()
    assert actual.status_code == status_code


def test_base_error_is_not_mapped() -> None:
    """The base class has no entry, so it falls back to a generic 500."""
    assert AGUIError not in AGUI_HTTP_MAPPINGS
