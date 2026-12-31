"""AG-UI adapter that accepts tool results for tool calls in stored history.

In server mode the client sends only the messages added since the last
assistant message, and the stored history is passed to the run separately as
``message_history``. When the previous run ended on a frontend tool call, the
next request carries just the tool result. Pydantic AI's ``load_messages``
only looks for the matching tool call in the request's own messages, so it
rejects that result. The adapter here also looks in the stored history.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Any

from ag_ui.core import AssistantMessage, FunctionCall, ToolCall, ToolMessage
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.output import OutputDataT
from pydantic_ai.tools import AgentDepsT
from pydantic_ai.ui.ag_ui import AGUIAdapter

from agui.errors import UnknownToolCallError

# Id of the synthetic assistant message that carries stored tool calls into
# ``load_messages``. It never reaches the model or the client.
_STORED_TOOL_CALLS_MESSAGE_ID = "lightspeed-stored-tool-calls"


def get_pending_tool_calls(history: Sequence[ModelMessage]) -> dict[str, ToolCallPart]:
    """Return the tool calls in ``history`` that have no result yet.

    A tool call counts as answered once a later request holds a tool return
    or retry prompt with the same tool call id.

    Parameters:
        history: Stored messages, oldest first.

    Returns:
        Unanswered tool calls keyed by tool call id, in call order.

    """
    pending: dict[str, ToolCallPart] = {}
    for message in history:
        if isinstance(message, ModelResponse):
            for response_part in message.parts:
                if isinstance(response_part, ToolCallPart):
                    pending[response_part.tool_call_id] = response_part
        elif isinstance(message, ModelRequest):
            for request_part in message.parts:
                if isinstance(request_part, (ToolReturnPart, RetryPromptPart)):
                    pending.pop(request_part.tool_call_id, None)
    return pending


def _to_agui_tool_call(part: ToolCallPart) -> ToolCall:
    """Convert a stored tool call into an AG-UI tool call."""
    return ToolCall(
        id=part.tool_call_id,
        function=FunctionCall(name=part.tool_name, arguments=part.args_as_json_str()),
    )


@dataclass
class HistoryAwareAGUIAdapter(AGUIAdapter[AgentDepsT, OutputDataT]):
    """AG-UI adapter whose tool results may answer tool calls in stored history.

    Only tool calls that have no result in ``stored_history`` are matched, so
    a client cannot attach a second result to a call that was already
    answered. With an empty ``stored_history`` (client mode) the adapter
    behaves like ``AGUIAdapter``, except that a tool result with no matching
    tool call raises ``UnknownToolCallError`` instead of ``ValueError``.

    ``stored_history`` is used only to match tool results. It must still be
    passed to ``run_stream`` as ``message_history``.

    Attributes:
        stored_history: Stored messages that precede the run input.

    """

    stored_history: Sequence[ModelMessage] = field(default_factory=list)

    @cached_property
    def messages(self) -> list[ModelMessage]:
        """Pydantic AI messages from the AG-UI run input.

        Tool results that answer a pending stored tool call are loaded as if
        the call had been sent in the request. The stored calls are not part
        of the returned messages, because the run already receives them
        through ``message_history``.

        Returns:
            The run input's messages, converted to Pydantic AI messages.

        Raises:
            UnknownToolCallError: A tool result matches neither a tool call in
                the run input nor a pending stored tool call.

        """
        run_messages = list(self.run_input.messages)
        stored_calls = self._get_stored_tool_calls_to_load(run_messages)
        if not stored_calls:
            return self.load_messages(
                run_messages, preserve_file_data=self.preserve_file_data
            )

        prefix = AssistantMessage(
            id=_STORED_TOOL_CALLS_MESSAGE_ID,
            tool_calls=[_to_agui_tool_call(part) for part in stored_calls],
        )
        loaded = self.load_messages(
            [prefix, *run_messages], preserve_file_data=self.preserve_file_data
        )
        return _drop_leading_parts(loaded, len(stored_calls))

    def _get_stored_tool_calls_to_load(
        self, run_messages: Sequence[Any]
    ) -> list[ToolCallPart]:
        """Return the stored tool calls answered by tool results in the run input.

        Parameters:
            run_messages: The AG-UI messages from the run input.

        Returns:
            Pending stored tool calls answered in the run input, in call order.

        Raises:
            UnknownToolCallError: A tool result matches neither a tool call in
                the run input nor a pending stored tool call.

        """
        request_call_ids = {
            tool_call.id
            for message in run_messages
            if isinstance(message, AssistantMessage)
            for tool_call in message.tool_calls or []
        }
        answered_ids = [
            message.tool_call_id
            for message in run_messages
            if isinstance(message, ToolMessage)
            and message.tool_call_id not in request_call_ids
        ]
        if not answered_ids:
            return []

        pending = get_pending_tool_calls(self.stored_history)
        unknown_ids = [call_id for call_id in answered_ids if call_id not in pending]
        if unknown_ids:
            raise UnknownToolCallError(unknown_ids)
        answered = set(answered_ids)
        return [part for call_id, part in pending.items() if call_id in answered]


def _drop_leading_parts(messages: list[ModelMessage], count: int) -> list[ModelMessage]:
    """Remove the first ``count`` parts of the first message.

    The synthetic assistant message is loaded first, so its tool calls are
    the first parts of the first message. If the run input starts with an
    assistant message, its parts are merged into the same response and are
    kept; otherwise the emptied response is dropped.

    Parameters:
        messages: Loaded messages, starting with the synthetic tool calls.
        count: Number of synthetic tool call parts to remove.

    Returns:
        The messages without the synthetic tool calls.

    """
    first, rest = messages[0], messages[1:]
    if not isinstance(first, ModelResponse):
        raise TypeError(
            "Expected the stored tool calls to load as a model response, "
            f"got {type(first).__name__}"
        )
    remaining_parts = first.parts[count:]
    if not remaining_parts:
        return rest
    return [replace(first, parts=remaining_parts), *rest]
