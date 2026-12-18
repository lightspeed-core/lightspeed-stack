"""Resolved request state for an agent-loop Responses run."""

from dataclasses import dataclass
from typing import Optional

from fastapi import BackgroundTasks
from pydantic_ai import CancellationToken

from agent.execution.prepared import AgentRun, PreparedRun
from models.api.requests.responses import ResponsesRequest
from responses.projector import OpenResponsesEventStream
from responses.prompt.types import ResponsesAgentRunInput

type ResponsesAgentRun = AgentRun[OpenResponsesEventStream]


@dataclass(kw_only=True)
class PreparedResponsesRun(PreparedRun):  # pylint: disable=too-many-instance-attributes
    """Resolved request state passed from prepare through execute to finalize.

    Attributes:
        original_request: Request body; conversation reflects resolved id when present.
        run_input: Prompt, history, and deferred tool results for the agent.
        filter_server_tools: Whether to hide merged server MCP from output.
        background_tasks: FastAPI tasks for async telemetry.
        rh_identity_context: Red Hat identity fields for Splunk events.
        user_agent: Sanitized User-Agent header when present.
        input_text: Concatenated user-visible text from input.
        rendered_prompt: Rendered catalog prompt passed as stream instructions,
            separate from request instructions on settings.
        cancellation_token: Token the interrupt endpoint cancels, set for a
            streaming request; the run is registered under its response id
            (LCORE-4767). ``None`` for ``stream: false``.

    """

    original_request: ResponsesRequest
    run_input: ResponsesAgentRunInput
    filter_server_tools: bool
    background_tasks: BackgroundTasks
    rh_identity_context: tuple[str, str]
    user_agent: Optional[str]
    input_text: str
    rendered_prompt: Optional[str] = None
    cancellation_token: Optional[CancellationToken] = None
