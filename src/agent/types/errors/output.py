"""Errors raised while building an agent output contract from a request."""


class AgentOutputError(Exception):
    """Base class for agent output contract errors at the HTTP boundary."""


class InvalidTextFormatError(AgentOutputError):
    """A Responses ``text.format`` value cannot start a run."""

    def __init__(self, cause: str) -> None:
        """Store why the format is rejected.

        Parameters:
            cause: Human-readable rejection reason for the client.

        """
        self.cause = cause
        super().__init__(cause)
