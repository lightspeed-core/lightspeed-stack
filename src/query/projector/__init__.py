"""Projectors that turn a pydantic-ai agent run into the query endpoints' contracts."""

from query.projector.event_stream import StreamingQueryEventStream

__all__ = ["StreamingQueryEventStream"]
