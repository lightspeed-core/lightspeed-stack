"""Unit tests for AG-UI endpoint helpers."""

import sqlite3
from typing import Any, Optional

import psycopg2
import pytest
from pydantic_ai import RunUsage
from pytest_mock import MockerFixture, MockType

from agent.metadata import build_resolved_model_metadata
from utils.agui import record_run_token_usage


def _run_result(mocker: MockerFixture, metadata: Optional[dict[str, Any]]) -> MockType:
    """Return a completed-run stand-in with the given metadata and fixed usage."""
    run_result = mocker.Mock()
    run_result.metadata = metadata
    run_result.usage = RunUsage(input_tokens=10, output_tokens=5, requests=2)
    return run_result


def _patch(mocker: MockerFixture) -> tuple[MockType, MockType, MockType]:
    """Patch configuration, consume_tokens and the logger in ``utils.agui``."""
    config = mocker.patch("utils.agui.configuration")
    consume = mocker.patch("utils.agui.consume_tokens")
    logger = mocker.patch("utils.agui.logger")
    return config, consume, logger


def test_records_usage_with_resolved_model(mocker: MockerFixture) -> None:
    """Usage is charged to the user with the ids from the run metadata."""
    config, consume, logger = _patch(mocker)
    run_result = _run_result(mocker, build_resolved_model_metadata("openai", "gpt"))

    record_run_token_usage(run_result, "user-1")

    consume.assert_called_once_with(
        quota_limiters=config.quota_limiters,
        token_usage_history=config.token_usage_history,
        user_id="user-1",
        input_tokens=10,
        output_tokens=5,
        model_id="gpt",
        provider_id="openai",
    )
    logger.warning.assert_not_called()
    logger.exception.assert_not_called()


@pytest.mark.parametrize("metadata", [None, {}, {"lightspeed": {"model_id": "gpt"}}])
def test_missing_resolved_model_skips_accounting(
    mocker: MockerFixture, metadata: Optional[dict[str, Any]]
) -> None:
    """Without resolved ids the run is not charged and a warning is logged."""
    _, consume, logger = _patch(mocker)

    record_run_token_usage(_run_result(mocker, metadata), "user-1")

    consume.assert_not_called()
    logger.warning.assert_called_once()


@pytest.mark.parametrize(
    "error",
    [psycopg2.Error("pg down"), sqlite3.Error("locked"), ValueError("bad value")],
)
def test_quota_database_error_is_logged_not_raised(
    mocker: MockerFixture, error: Exception
) -> None:
    """A failing quota update is logged and does not propagate."""
    _, consume, logger = _patch(mocker)
    consume.side_effect = error
    run_result = _run_result(mocker, build_resolved_model_metadata("openai", "gpt"))

    record_run_token_usage(run_result, "user-1")

    consume.assert_called_once()
    logger.exception.assert_called_once()
