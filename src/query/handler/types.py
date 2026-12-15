"""Resolved request state for a query agent run."""

from dataclasses import dataclass
from typing import Optional

from pydantic_ai import CancellationToken
from pydantic_ai.messages import UserContent

from agent.execution.prepared import AgentRun, PreparedRun
from models.api.requests import QueryRequest
from query.projector import QueryEventStream
from utils.suid import normalize_conversation_id

type QueryPrompt = str | list[UserContent]
type QueryAgentRun = AgentRun[QueryEventStream]


@dataclass(kw_only=True)
class PreparedQueryRun(PreparedRun):  # pylint: disable=too-many-instance-attributes
    """Resolved query request state passed from prepare through execute.

    Attributes:
        original_request: Incoming query body.
        prompt: User prompt after text attachments; images as multimodal parts.
        request_id: SUID used on the streaming start event and interrupt API.
        media_type: Payload encoding for streaming events (JSON or plain text).
        cancellation_token: Set for streaming runs registered with the interrupt API.

    """

    original_request: QueryRequest
    prompt: QueryPrompt
    request_id: str
    media_type: str
    cancellation_token: Optional[CancellationToken] = None

    @property
    def client_conversation_id(self) -> str:
        """Conversation id without a ``conv_`` prefix, or empty when unset."""
        if self.resolved.conversation_id is None:
            return ""
        return normalize_conversation_id(self.resolved.conversation_id)
