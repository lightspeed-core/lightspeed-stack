"""OpenResponses stream events for policy refusals."""

from typing import Final, cast

from responses.models.content import RefusalPart
from responses.models.events import (
    ResponseContentPartAddedEvent,
    ResponseContentPartDoneEvent,
    ResponseOutputItemAddedEvent,
    ResponseOutputItemDoneEvent,
    ResponseRefusalDeltaEvent,
    ResponseRefusalDoneEvent,
    ResponseStreamEvent,
)
from responses.models.items import ResponseMessage
from responses.projector.sequence import EventSequence

DEFAULT_REFUSAL_TEXT: Final[str] = (
    "I cannot process this request due to policy restrictions."
)


def refusal_message(item_id: str, text: str, status: str) -> ResponseMessage:
    """Build an assistant message that carries refusal content.

    Args:
        item_id: Output item id.
        text: Refusal text.
        status: Item status such as in_progress or completed.

    Returns:
        Assistant message with a refusal content part.

    """
    return ResponseMessage(
        type="message",
        role="assistant",
        content=[RefusalPart(refusal=text)],
        id=item_id,
        status=status,
    )


def refusal_stream_events(
    *,
    response_id: str,
    item: ResponseMessage,
    output_index: int,
    text: str,
    sequence: EventSequence,
) -> list[ResponseStreamEvent]:
    """Build stream events that open, stream, and close a refusal message.

    Args:
        response_id: Parent response id.
        item: Completed refusal message. A copy with empty content is sent on
            output_item.added; this populated item is sent on output_item.done.
        output_index: Index of the item in output.
        text: Refusal text.
        sequence: Shared counter for client-visible sequence numbers.

    Returns:
        OpenResponses events with sequence numbers assigned.

    """
    item_id = cast(str, item.id)
    added_part = RefusalPart(refusal="")
    done_part = RefusalPart(refusal=text)
    return [
        ResponseOutputItemAddedEvent(
            response_id=response_id,
            item=item.model_copy(update={"content": [], "status": "in_progress"}),
            output_index=output_index,
            sequence_number=sequence.next(),
        ),
        ResponseContentPartAddedEvent(
            content_index=0,
            response_id=response_id,
            item_id=item_id,
            output_index=output_index,
            part=added_part,
            sequence_number=sequence.next(),
        ),
        ResponseRefusalDeltaEvent(
            content_index=0,
            delta=text,
            item_id=item_id,
            output_index=output_index,
            sequence_number=sequence.next(),
        ),
        ResponseRefusalDoneEvent(
            content_index=0,
            refusal=text,
            item_id=item_id,
            output_index=output_index,
            sequence_number=sequence.next(),
        ),
        ResponseContentPartDoneEvent(
            content_index=0,
            response_id=response_id,
            item_id=item_id,
            output_index=output_index,
            part=done_part,
            sequence_number=sequence.next(),
        ),
        ResponseOutputItemDoneEvent(
            response_id=response_id,
            item=item,
            output_index=output_index,
            sequence_number=sequence.next(),
        ),
    ]
