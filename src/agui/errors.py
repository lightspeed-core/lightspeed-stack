"""Errors raised while resolving AG-UI server-mode runs."""


class AGUIError(Exception):
    """Base class for AG-UI errors translated at the HTTP boundary."""


class ServerModeUnavailableError(AGUIError):
    """Server mode was requested but agent step persistence is disabled.

    Server mode relies on Lightspeed keeping the chat history in the agent
    step store; without one, every run would start with no history.
    """

    def __init__(self) -> None:
        """Describe why server mode cannot be used."""
        super().__init__("Server mode requires agent step persistence")


class RunIdConflictError(AGUIError):
    """A client-supplied id for a new run is already in use."""

    def __init__(self, run_id: str) -> None:
        """Store the reused run id."""
        self.run_id = run_id
        super().__init__(f"Run {run_id} already exists")


class RunThreadMismatchError(AGUIError):
    """The requested thread cannot continue from the requested parent run."""

    def __init__(self, thread_id: str, parent_run_id: str, reason: str) -> None:
        """Store the thread, parent run, and why they are incompatible."""
        self.thread_id = thread_id
        self.parent_run_id = parent_run_id
        self.reason = reason
        super().__init__(
            f"Thread {thread_id} cannot continue from run {parent_run_id}: {reason}"
        )
