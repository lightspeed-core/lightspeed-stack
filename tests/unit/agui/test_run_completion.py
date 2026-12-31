"""Unit tests for AG-UI run completes integration functions"""

import sqlite3

import psycopg2
import pytest
from pydantic_ai import RunUsage
from pytest_mock import MockerFixture, MockType

from agui.run_completion import record_run_token_usage


def _run_result(mocker: MockerFixture) -> MockType:
    """Return a completed-run stand-in with the given metadata and fixed usage."""
    run_result = mocker.Mock()
    run_result.usage = RunUsage(input_tokens=10, output_tokens=5, requests=2)
    return run_result


def _patch(mocker: MockerFixture) -> tuple[MockType, MockType, MockType]:
    """Patch configuration, consume_tokens and the logger in ``utils.agui``."""
    config = mocker.patch("agui.run_completion.configuration")
    consume = mocker.patch("agui.run_completion.consume_tokens")
    logger = mocker.patch("agui.run_completion.logger")
    return config, consume, logger


def test_records_usage_with_resolved_model(mocker: MockerFixture) -> None:
    """Usage is charged to the user with the provider and model ids."""
    config, consume, logger = _patch(mocker)
    run_result = _run_result(mocker)

    record_run_token_usage(run_result, "user-1", "openai", "gpt-5.2")

    consume.assert_called_once_with(
        quota_limiters=config.quota_limiters,
        token_usage_history=config.token_usage_history,
        user_id="user-1",
        input_tokens=10,
        output_tokens=5,
        model_id="gpt-5.2",
        provider_id="openai",
    )
    logger.exception.assert_not_called()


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
    run_result = _run_result(mocker)

    record_run_token_usage(run_result, "user-1", "openai", "gpt-5.2")

    consume.assert_called_once()
    logger.exception.assert_called_once()
