"""Product projector interface over native agent events."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

from pydantic_ai.ui import NativeEvent


class AgentEventProjector[EventT](ABC):
    """Product projector over native agent events."""

    @abstractmethod
    def transform_stream(
        self, stream: AsyncIterator[NativeEvent]
    ) -> AsyncIterator[EventT]:
        """Project native agent events into product events."""

    @abstractmethod
    def encode_event(self, event: EventT) -> str:
        """Encode one projected event as a stream body chunk."""

    @abstractmethod
    async def consume(self, stream: AsyncIterator[NativeEvent]) -> object:
        """Drain a non-streaming native event sequence."""
