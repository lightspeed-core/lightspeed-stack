"""Step persistence settings for an agent."""

from __future__ import annotations

from dataclasses import dataclass

from models.api.requests import AGUIForwardedProps, QueryRequest
from models.api.requests.responses import ResponsesRequest


@dataclass
class StepPersistenceSettings:
    """Settings for step persistence."""

    enabled: bool = True

    @classmethod
    def from_query_request(
        cls,
        request: QueryRequest,  # pylint: disable=unused-argument
    ) -> StepPersistenceSettings:
        """Build step persistence settings for a query.

        The query does not select step persistence. ``request`` is accepted so
        every setting is built the same way. Persistence stays enabled; the
        history service returns no capability when the store is a no-op.

        Parameters:
            request: Incoming query. Step persistence selection does not read it.

        Returns:
            Step persistence settings with ``enabled`` set to True.

        """
        return cls()

    @classmethod
    def from_agui_request(cls, request: AGUIForwardedProps) -> StepPersistenceSettings:
        """Build step persistence settings for an AG-UI request.

        Persistence is enabled only in ``server`` mode, where Lightspeed owns
        the chat history. In ``client`` mode the client keeps the history, so
        steps are not persisted.

        Parameters:
            request: Lightspeed options from the AG-UI request's
                ``forwardedProps``. ``mode`` selects whether to persist steps.

        Returns:
            Step persistence settings with ``enabled`` set to True only when
            ``mode`` is ``server``.

        """
        return cls(enabled=request.mode == "server")

    @classmethod
    def from_responses_request(
        cls, request: ResponsesRequest
    ) -> StepPersistenceSettings:
        """Build step persistence settings for a Responses request.

        ``enabled`` follows the request ``store`` flag.

        Parameters:
            request: Incoming Responses request.

        Returns:
            Step persistence settings with ``enabled`` set to ``store``.

        """
        return cls(enabled=request.store)
