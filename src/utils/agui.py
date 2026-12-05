"""Helpers for the AG-UI endpoint: token accounting and a Lightspeed event stream."""

import sqlite3
from collections.abc import AsyncIterator
from typing import Any

import psycopg2
from ag_ui.core import (
    BaseEvent,
    RunAgentInput,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
)
from pydantic_ai import AgentRunResult, AgentRunResultEvent, TextPart
from pydantic_ai.output import OutputDataT
from pydantic_ai.tools import AgentDepsT
from pydantic_ai.ui import UIEventStream
from pydantic_ai.ui.ag_ui import AGUIAdapter, AGUIEventStream

from agent.metadata import get_resolved_model
from configuration import configuration
from log import get_logger
from utils.quota_utils import consume_tokens
from utils.token_counter import TokenCounter

logger = get_logger(__name__)


def record_run_token_usage(run_result: AgentRunResult[Any], user_id: str) -> None:
    """Charge a completed agent run's token usage against the quota limiters.

    Runs after the response has been streamed, so it never raises: when the
    resolved model ids are missing from the run metadata, or the quota
    database update fails, the problem is logged and accounting is skipped.

    Parameters:
        run_result: The completed agent run. Its metadata must carry the
            resolved provider/model ids written by ``AgentFactory``.
        user_id: User the tokens are charged to.

    """
    resolved = get_resolved_model(run_result.metadata)
    if resolved is None:
        logger.warning(
            "Run metadata has no resolved model ids; skipping token accounting"
        )
        return
    provider_id, model_id = resolved
    token_counter = TokenCounter.from_run_usage(run_result.usage)

    try:
        consume_tokens(
            quota_limiters=configuration.quota_limiters,
            token_usage_history=configuration.token_usage_history,
            user_id=user_id,
            input_tokens=token_counter.input_tokens,
            output_tokens=token_counter.output_tokens,
            model_id=model_id,
            provider_id=provider_id,
        )
    except (psycopg2.Error, sqlite3.Error, ValueError):
        logger.exception("Error consuming tokens; skipping token accounting")


class LightspeedAGUIEventStream(AGUIEventStream[AgentDepsT, OutputDataT]):
    """AG-UI event stream with lightspeed-specific overrides."""

    _text_was_emitted: bool = False

    # The logic here is to catch the violation message. But, we also have to fix the problem that
    # during wrap_run the AGUI does not provide ctx.prompt and the most current user prompt is in
    # the ctx.messages
    async def handle_text_start(
        self, part: TextPart, follows_text: bool = False
    ) -> AsyncIterator[BaseEvent]:
        """Track whether any text was emitted during the stream.

        Parameters:
            part: The text part that started.
            follows_text: Whether the part directly follows another text part.

        Yields:
            The events produced by the base AG-UI stream.

        """
        self._text_was_emitted = True
        async for e in super().handle_text_start(part, follows_text):
            yield e

    async def handle_run_result(
        self, event: AgentRunResultEvent[Any]
    ) -> AsyncIterator[BaseEvent]:
        """Emit the final output as a text message when no text was streamed.

        A capability can end the run without the model streaming any text (for
        example a shield returning a rejection message). In that case the
        output would never reach the client, so it is sent as one text message.

        Parameters:
            event: The agent run result event.

        Yields:
            Text message start, content, and end events, or nothing when text
            was already streamed or the output is not a non-empty string.

        """
        if (
            not self._text_was_emitted
            and isinstance(event.result.output, str)
            and event.result.output
        ):
            msg_id = self.new_message_id()
            yield TextMessageStartEvent(message_id=msg_id)
            yield TextMessageContentEvent(message_id=msg_id, delta=event.result.output)
            yield TextMessageEndEvent(message_id=msg_id)


class LightspeedAGUIAdapter(AGUIAdapter[AgentDepsT, OutputDataT]):
    """AG-UI adapter that streams events through ``LightspeedAGUIEventStream``."""

    def build_event_stream(
        self,
    ) -> UIEventStream[RunAgentInput, BaseEvent, AgentDepsT, OutputDataT]:
        """Build the Lightspeed AG-UI event stream for this run.

        Returns:
            A ``LightspeedAGUIEventStream`` bound to this adapter's run input.

        """
        return LightspeedAGUIEventStream(
            self.run_input, accept=self.accept, ag_ui_version=self.ag_ui_version
        )
