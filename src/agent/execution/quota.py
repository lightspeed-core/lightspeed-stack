"""Quota charging for agent runs."""

from __future__ import annotations

from agent.execution.prepared import PreparedRun
from configuration import configuration
from models.common.turn_summary import TurnSummary
from utils.query import consume_query_tokens
from utils.quota_utils import get_available_quotas


def consume_run_tokens(prepared: PreparedRun, turn_summary: TurnSummary) -> None:
    """Charge quota and refresh remaining quotas for the user."""
    consume_query_tokens(
        user_id=prepared.auth[0],
        model_id=prepared.settings.model_id,
        token_usage=turn_summary.token_usage,
    )
    prepared.available_quotas.update(
        get_available_quotas(
            quota_limiters=configuration.quota_limiters,
            user_id=prepared.auth[0],
        )
    )
