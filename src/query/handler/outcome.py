"""Success and failure hooks for a query agent run."""

from query.handler.types import PreparedQueryRun, QueryAgentRun


def on_run_error(
    prepared: PreparedQueryRun, run: QueryAgentRun, exc: Exception
) -> None:
    """Query records failure only through the projector; hooks are no-ops."""
    _ = (prepared, run, exc)


def on_run_success(prepared: PreparedQueryRun, run: QueryAgentRun) -> None:
    """Query does not emit product-specific success telemetry yet."""
    _ = (prepared, run)
