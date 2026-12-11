"""Work done after an AG-UI agent run completes (token accounting)."""

import sqlite3
from typing import Any

import psycopg2
from pydantic_ai import AgentRunResult

from configuration import configuration
from log import get_logger
from utils.quota_utils import consume_tokens
from utils.token_counter import TokenCounter

logger = get_logger(__name__)


def record_run_token_usage(
    run_result: AgentRunResult[Any], user_id: str, provider_id: str, model_id: str
) -> None:
    """Charge a completed agent run's token usage against the quota limiters.

    Runs after the response has been streamed, so it never raises: when the
    resolved model ids are missing from the run metadata, or the quota
    database update fails, the problem is logged and accounting is skipped.

    Parameters:
        run_result: The completed agent run. Its metadata must carry the
            resolved provider/model ids written by ``AgentFactory``.
        user_id: User the tokens are charged to.

    """
    token_counter = TokenCounter.from_run_usage(run_result.usage)

    try:
        consume_tokens(
            quota_limiters=configuration.quota_limiters,
            token_usage_history=configuration.token_usage_history,
            user_id=user_id,
            input_tokens=token_counter.input_tokens,
            output_tokens=token_counter.output_tokens,
            model_id=model_id,
            provider_id=provider_id,
        )
    except (psycopg2.Error, sqlite3.Error, ValueError):
        logger.exception("Error consuming tokens; skipping token accounting")
