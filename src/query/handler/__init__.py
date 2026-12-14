"""Query adapter: map ``/v1/query`` and ``/v1/streaming_query`` onto an agent run."""

from query.handler.dispatch import handle_query

__all__ = ["handle_query"]
