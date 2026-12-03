"""Projectors that turn a pydantic-ai agent run into the query endpoints' contracts."""

from query.projector.event_stream import StreamingQueryEventStream
from query.projector.result import QueryResultProjector

__all__ = ["QueryResultProjector", "StreamingQueryEventStream"]
