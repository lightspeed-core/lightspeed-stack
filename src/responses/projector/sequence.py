"""Monotonic sequence numbers for OpenResponses stream events."""

from dataclasses import dataclass, field


@dataclass
class EventSequence:  # pylint: disable=too-few-public-methods
    """Assigns increasing sequence numbers to projected stream events."""

    _value: int = field(default=0, init=False, repr=False)

    def next(self) -> int:
        """Return the next event sequence number."""
        number = self._value
        self._value += 1
        return number
