"""Tests for quota charging on agent runs."""

from types import SimpleNamespace

from pytest_mock import MockerFixture

from agent.execution.quota import consume_run_tokens
from models.common.turn_summary import TurnSummary
from tests.unit.agent.execution.helpers import make_prepared
from utils.token_counter import TokenCounter


def test_consume_run_tokens_charges_and_refreshes_quotas(
    mocker: MockerFixture,
) -> None:
    """Quota charge uses the turn usage and writes remaining quotas onto prepared."""
    prepared = make_prepared()
    summary = TurnSummary(token_usage=TokenCounter(input_tokens=4, output_tokens=2))
    consume = mocker.patch("agent.execution.quota.consume_query_tokens")
    mocker.patch(
        "agent.execution.quota.get_available_quotas",
        return_value={"daily": 9},
    )
    mocker.patch(
        "agent.execution.quota.configuration",
        SimpleNamespace(quota_limiters=[]),
    )

    consume_run_tokens(prepared, summary)

    consume.assert_called_once_with(
        user_id="mock_user_id",
        model_id=prepared.settings.model_id,
        token_usage=summary.token_usage,
    )
    assert prepared.available_quotas == {"daily": 9}
