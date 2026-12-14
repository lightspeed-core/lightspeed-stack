"""Agent streaming helpers for the streaming_query flow."""

# pylint: disable=R0913,R0914, R0917

from __future__ import annotations

import asyncio
import datetime
import time
from collections.abc import AsyncIterator
from functools import singledispatch
from typing import TYPE_CHECKING, Final, Optional

from fastapi import HTTPException
from ogx_client import ApiException
from opentelemetry import trace
from pydantic_ai import (
    Agent,
    AgentRunError,
    AgentRunResultEvent,
    RunCancelled,
    ToolReturnPart,
)
from pydantic_ai.messages import (
    AgentStreamEvent,
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelResponse,
    NativeToolCallPart,
    NativeToolReturnPart,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
)

from configuration import configuration
from constants import ENDPOINT_PATH_STREAMING_QUERY, MEDIA_TYPE_JSON
from log import get_logger
from models.common.agents import (
    AgentRunDeps,
    AgentTurnAccumulator,
    AgentTurnArtifacts,
    CompactionStreamPayload,
    EndStreamPayload,
    ErrorStreamPayload,
    InterruptedStreamPayload,
    StartStreamPayload,
    StreamEventPayload,
    TokenStreamPayload,
    ToolCallStreamPayload,
    ToolResultStreamPayload,
    TurnCompleteStreamPayload,
    public_context_status,
)
from models.common.turn_summary import ContextStatus, TurnSummary
from utils.agents.error_handler import map_agent_inference_error
from utils.agents.query import (
    AgentFinishReason,
    extract_agent_token_usage,
    get_agent_finish_reason,
    get_finish_reason_error,
)
from utils.agents.tool_processor import (
    process_function_tool_call,
    process_function_tool_result,
    process_native_tool_call,
    process_native_tool_result,
)
from utils.blocked_turns import shield_refusal_of
from utils.conversation_compaction import (
    agent_prompt_text,
)
from utils.otel_tracing import (
    SpanAttributes,
    SpanEvents,
    add_span_event,
    llm_inference_span_attributes,
    root_span_turn_attributes,
    set_span_attributes,
)
from utils.pending_turn import PendingTurn
from utils.pydantic_ai_helpers import build_agent, captured_output_items
from utils.query import (
    build_multimodal_input,
    consume_query_tokens,
    extract_provider_and_model_from_model_id,
    store_query_results,
)
from utils.quota_utils import get_available_quotas
from utils.referenced_documents import deduplicate_referenced_documents
from utils.responses import (
    maybe_get_topic_summary,
)
from utils.stream_interrupts import (
    build_interrupted_response,
    deregister_stream,
    persist_interrupted_turn,
)
from utils.tiered_compaction import CompactionStartedEvent
from utils.token_counter import TokenCounter

if TYPE_CHECKING:
    from models.common.query import Attachment
    from models.common.responses.contexts import ResponseGeneratorContext
    from models.common.responses.responses_api_params import ResponsesApiParams

type AgentDispatchEvent = AgentStreamEvent | AgentRunResultEvent

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)

DEFAULT_REFUSAL_RESPONSE: Final[str] = (
    "I cannot process this request due to policy restrictions."
)


async def retrieve_agent_response_generator(
    responses_params: ResponsesApiParams,
    context: ResponseGeneratorContext,
    endpoint_path: str,
    no_tools: bool = False,
    image_attachments: Optional[list[Attachment]] = None,
) -> tuple[AsyncIterator[str], TurnSummary, AgentTurnArtifacts]:
    """Return the SSE generator, turn summary, and PAI artifacts for an agent run.

    Args:
        responses_params: Prepared Responses API parameters.
        context: Streaming request context.
        endpoint_path: Endpoint path used for metric labeling.
        no_tools: Whether to skip tool processing.
        image_attachments: Image attachments for multimodal prompt construction.

    Returns:
        Tuple of SSE async iterator, mutable turn summary, and PAI artifacts.

    """
    turn_summary = TurnSummary()
    artifacts = AgentTurnArtifacts()
    try:
        agent = build_agent(
            context.client,
            responses_params,
            configuration,
            shields=context.query_request.shield_ids,
            no_tools=no_tools,
        )
        run_deps = AgentRunDeps()

        return (
            agent_response_generator(
                agent,
                run_deps,
                responses_params,
                context,
                turn_summary,
                endpoint_path,
                artifacts,
                image_attachments=image_attachments,
            ),
            turn_summary,
            artifacts,
        )
    except (AgentRunError, ApiException, RuntimeError) as exc:
        response = map_agent_inference_error(exc, responses_params.model)
        raise HTTPException(**response.model_dump()) from exc


async def _persist_compacted_turn(
    context: ResponseGeneratorContext,
    turn: PendingTurn,
    turn_summary: TurnSummary,
) -> None:
    """Append a completed compacted turn to the conversation (LCORE-3883).

    In compacted mode the ``conversation`` parameter is not sent, so OGX does
    not store the turn and lightspeed-stack must append it itself, keeping the
    recent-turn buffer and the audit history intact for the next request.

    Parameters:
        context: Streaming request context, used for error reporting.
        turn: The pending turn of the request. Nothing is written when OGX
            stores the turn itself.
        turn_summary: Completed turn, carrying the captured output items
            and, when a shield rejected the run, the refusal; the turn is then
            stored as a blocked turn (LCORE-3788).

    """
    if not turn.ours:
        return
    try:
        await turn.store_agent_turn(
            turn_summary.output_items, turn_summary.shield_refusal
        )
    except Exception:  # pylint: disable=broad-except
        # The client already has its answer, so the stream still succeeds; the
        # cost of the failure is that the next request loses this turn.
        logger.exception(
            "Failed to append compacted turn to conversation for request %s",
            context.request_id,
        )


def _text_of_cancelled_run(cancelled: RunCancelled) -> list[str]:
    """Return the text parts the cancelled run produced in this turn.

    Parameters:
        cancelled: The exception pydantic-ai raised for the cancelled run.

    Returns:
        The text contents of the model responses among the run's new messages,
        in order; empty when the run was cancelled before any model text.

    """
    return [
        part.content
        for message in cancelled.new_messages()
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, TextPart) and part.content
    ]


async def _finish_interrupted_turn(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    cancelled: RunCancelled,
    context: ResponseGeneratorContext,
    responses_params: ResponsesApiParams,
    turn_summary: TurnSummary,
    background_topic_summary_tasks: list[asyncio.Task[None]],
    turn: PendingTurn,
    media_type: str,
    endpoint_path: str,
) -> AsyncIterator[str]:
    """Finish the turn of a run an interrupt cancelled, and end the stream.

    The text the client has seen is what was projected as tokens; when nothing
    was projected, the text the run completed before the cancellation is taken
    from its messages, so the client and the stored turn agree. The text is
    repaired and the interruption indicator appended, the turn is stored once
    as interrupted, and the client receives what it is still missing followed
    by the ``interrupted`` event. A cancellation before any model text is an
    interrupt all the same: the client gets the indicator alone, and the turn
    is stored with the blocked mark, since no shield is known to have passed
    its question (LCORE-4604); a later compacted request leaves it out.

    Parameters:
        cancelled: The exception pydantic-ai raised for the cancelled run.
        context: The response generator context.
        responses_params: The Responses API parameters of the turn.
        turn_summary: Turn summary filled while streaming; its ``llm_response``
            is set to the stored text.
        background_topic_summary_tasks: Tracking list for the topic summary
            task the persistence may start.
        turn: The pending turn that stores the interrupted turn.
        media_type: Media type the events are serialized for.
        endpoint_path: Endpoint path the usage metrics are labelled with.

    Yields:
        The suffix token and the ``interrupted`` event.

    """
    if cancelled.usage.requests:
        # The model calls that completed before the interrupt are charged as
        # those of a finished turn are (LCORE-4738); an interrupt before any
        # completed call costs nothing.
        turn_summary.token_usage = extract_agent_token_usage(
            cancelled.usage, responses_params.model, endpoint_path
        )
        consume_query_tokens(
            user_id=context.user_id,
            model_id=responses_params.model,
            token_usage=turn_summary.token_usage,
        )
    tokens = turn_summary.partial_tokens or _text_of_cancelled_run(cancelled)
    full_text, suffix = build_interrupted_response(tokens)
    if not turn_summary.partial_tokens:
        # Nothing was streamed, so the whole text is still owed to the client.
        suffix = full_text
    turn_summary.llm_response = full_text
    await persist_interrupted_turn(
        context,
        responses_params,
        turn_summary,
        background_topic_summary_tasks,
        turn,
        blocked=not tokens,
    )
    yield serialize_event(
        TokenStreamPayload.create(chunk_id=turn_summary.next_chunk_id, token=suffix),
        media_type,
    )
    yield serialize_event(
        InterruptedStreamPayload.create(request_id=context.request_id),
        media_type,
    )


async def generate_agent_response(  # pylint: disable=too-many-statements
    generator: AsyncIterator[str],
    context: ResponseGeneratorContext,
    responses_params: ResponsesApiParams,
    turn_summary: TurnSummary,
    artifacts: AgentTurnArtifacts,
    background_topic_summary_tasks: list[asyncio.Task[None]],
    root_span: trace.Span,
    emit_start: bool = True,
    turn: Optional[PendingTurn] = None,
    context_status: ContextStatus = "full",
    summarization_usage: Optional[TokenCounter] = None,
    endpoint_path: str = ENDPOINT_PATH_STREAMING_QUERY,
) -> AsyncIterator[str]:
    """Wrap an agent SSE generator with cleanup logic.

    Re-yields events from the generator, handles errors, and ensures
    persistence and token consumption after completion.

    Args:
        generator: The base agent SSE generator to wrap.
        context: The response generator context.
        responses_params: The Responses API parameters.
        turn_summary: TurnSummary populated during streaming.
        artifacts: PAI run artifacts filled when the agent stream completes.
        background_topic_summary_tasks: Mutable list tracking fire-and-forget
            topic summary tasks for graceful shutdown.
        root_span: OpenTelemetry root span for this request.
        emit_start: Whether to emit the SSE start event. False when the caller
            (the compaction-aware wrapper) has already emitted it.
        turn: The pending turn of the request, which stores the turn when OGX
            does not (LCORE-3908). Required in compacted mode, where it
            carries the input as it arrived; created from the parameters
            otherwise.
        context_status: Whether the conversation context was sent in full
            ("full") or older turns were replaced by a summary ("summarized").
            Reported to the client in the SSE end event.
        summarization_usage: Usage of the summarization calls compaction made
            for this request (LCORE-3910). They were charged when they were
            made; here they are added to the usage the turn reports.
        endpoint_path: Endpoint path the usage of an interrupted run is
            recorded under.

    Yields:
        SSE-formatted strings from the wrapped generator.

    Raises:
        ValueError: When the request is compacted and no pending turn is given.
        TurnNotStoredError: When a compacted stream ran to its end and nobody
            tried to store its turn.

    """
    media_type = context.query_request.media_type or MEDIA_TYPE_JSON
    if turn is None:
        turn = PendingTurn.for_request(context.client, responses_params)
    stream_completed = False
    try:
        # The start event is sent inside the try, so that a client that goes
        # away right after it still reaches the finally, which removes the
        # run from the interrupt registry (LCORE-4733).
        if emit_start:
            yield serialize_event(
                StartStreamPayload.create(
                    conversation_id=context.conversation_id,
                    request_id=context.request_id,
                ),
                media_type,
            )
        with trace.use_span(  # pylint: disable=not-context-manager
            root_span, end_on_exit=False
        ):
            async for event in generator:
                yield event

        stream_completed = True

    except RunCancelled as cancelled:
        # The interrupt endpoint cancelled the run's token: pydantic-ai stopped
        # the run and reports what it completed, and the request, which was not
        # cancelled, finishes the interrupted turn (LCORE-4734).
        logger.info("Streaming request %s interrupted by user", context.request_id)
        async for event in _finish_interrupted_turn(
            cancelled,
            context,
            responses_params,
            turn_summary,
            background_topic_summary_tasks,
            turn,
            media_type,
            endpoint_path,
        ):
            yield event
    except (AgentRunError, ApiException, RuntimeError) as exc:
        error_response = map_agent_inference_error(exc, responses_params.model)
        yield serialize_event(
            ErrorStreamPayload.from_error_response(error_response),
            media_type,
        )
    finally:
        deregister_stream(context.request_id)

    if not stream_completed:
        root_span.end()
        return

    await _persist_compacted_turn(context, turn, turn_summary)
    # The stream ran to its end. Fail if its turn had to be stored here and
    # nobody did.
    turn.ensure_settled()

    should_generate_topic_summary = (
        context.query_request.conversation_id is None
        and bool(context.query_request.generate_topic_summary)
    )
    try:
        with trace.use_span(  # pylint: disable=not-context-manager
            root_span, end_on_exit=False
        ):
            topic_summary = await maybe_get_topic_summary(
                generate_topic_summary=should_generate_topic_summary,
                input_text=context.query_request.query,
                client=context.client,
                model_id=responses_params.model,
            )
    except HTTPException as exc:
        logger.warning(
            "Topic summary failed for request %s: %s",
            context.request_id,
            exc.detail,
        )
        detail: dict[str, str] = exc.detail if isinstance(exc.detail, dict) else {}
        yield serialize_event(
            ErrorStreamPayload.create(
                status_code=exc.status_code,
                response=detail.get("response", "Internal server error"),
                cause=detail.get("cause", str(exc.detail)),
            ),
            media_type,
        )
        root_span.end()
        return
    logger.info("Consuming tokens")
    consume_query_tokens(
        user_id=context.user_id,
        model_id=responses_params.model,
        token_usage=turn_summary.token_usage,
    )
    # The turn reports the summarization calls made for it as part of its
    # usage. They were charged when they were made.
    reported_usage = turn_summary.token_usage + (summarization_usage or TokenCounter())
    logger.info("Getting available quotas")
    available_quotas = get_available_quotas(
        quota_limiters=configuration.quota_limiters,
        user_id=context.user_id,
    )
    # The agent run's own compaction (LCORE-4694) counts as much as the
    # pre-agent one; the stream has ended, so the artifacts hold the run's deps.
    context_status = public_context_status(
        context_status, artifacts.run_context_status()
    )
    end_payload = EndStreamPayload.create(
        referenced_documents=turn_summary.referenced_documents,
        context_status=context_status,
        input_tokens=reported_usage.input_tokens,
        output_tokens=reported_usage.output_tokens,
        available_quotas=available_quotas,
    )
    yield serialize_event(end_payload, media_type)

    completed_at = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    logger.info("Storing query results")
    store_query_results(
        user_id=context.user_id,
        conversation_id=context.conversation_id,
        model=responses_params.model,
        completed_at=completed_at,
        started_at=context.started_at,
        summary=turn_summary,
        query=context.query_request.query,
        skip_userid_check=context.skip_userid_check,
        topic_summary=topic_summary,
    )

    # Set final OTEL root-span attributes (input set earlier; llm.* on llm.inference)
    add_span_event(root_span, SpanEvents.TURN_PERSISTED)
    set_span_attributes(
        root_span,
        root_span_turn_attributes(
            turn_summary,
            context.conversation_id,
            context_status == "summarized",
        ),
    )
    add_span_event(root_span, SpanEvents.LLM_RESPONSE_COMPLETED)
    root_span.end()

    logger.info("Agent streaming complete")


async def agent_response_generator(
    agent: Agent[AgentRunDeps, str],
    run_deps: AgentRunDeps,
    responses_params: ResponsesApiParams,
    context: ResponseGeneratorContext,
    turn_summary: TurnSummary,
    endpoint_path: str,
    artifacts: AgentTurnArtifacts,
    image_attachments: Optional[list[Attachment]] = None,
) -> AsyncIterator[str]:
    """Stream SSE events from an agent run and update the turn summary.

    Args:
        agent: Agent to execute.
        run_deps: Per-run deps passed to ``agent.run_stream_events``.
        responses_params: Prepared Responses API parameters.
        context: Streaming request context.
        turn_summary: Mutable summary to fill while streaming.
        endpoint_path: Endpoint path used for metric labeling.
        artifacts: PAI artifacts to record when the run completes.
        image_attachments: Image attachments for multimodal prompt construction.

    Yields:
        Serialized SSE event strings.

    """
    with tracer.start_as_current_span("llm.inference") as span:
        provider_id, model_id = extract_provider_and_model_from_model_id(
            responses_params.model
        )
        set_span_attributes(
            span,
            {
                SpanAttributes.LLM_MODEL_ID: model_id,
                SpanAttributes.LLM_PROVIDER_ID: provider_id,
            },
        )
        add_span_event(span, SpanEvents.LLM_INFERENCE_STARTED)
        inference_start_time = time.monotonic()

        media_type = context.query_request.media_type or MEDIA_TYPE_JSON
        dispatch_state = AgentTurnAccumulator(
            vector_store_ids=context.vector_store_ids,
            rag_id_mapping=context.rag_id_mapping,
            turn_summary=turn_summary,
            conversation_id=context.conversation_id,
        )
        if image_attachments:
            prompt = build_multimodal_input(
                agent_prompt_text(responses_params),
                image_attachments,
            )
        else:
            prompt = agent_prompt_text(responses_params)

        logger.debug("Starting agent streaming response processing")
        async with agent.run_stream_events(
            prompt,
            conversation_id=responses_params.conversation,
            deps=run_deps,
            cancellation_token=context.cancellation_token,
        ) as stream:
            async for event in stream:
                if payload := dispatch_stream_event(event, dispatch_state):
                    yield serialize_event(payload, media_type)

        inference_time = time.monotonic() - inference_start_time

        # Capture the structured output items OGX returned so compacted mode can
        # persist the turn exactly as OGX would have (LCORE-3883).
        turn_summary.output_items = captured_output_items(agent)

        if dispatch_state.run_result is None:
            logger.error("No final result received from agent run")
            return

        run_result = dispatch_state.run_result
        artifacts.record(run_result, run_deps)
        turn_summary.shield_refusal = shield_refusal_of(run_result)
        turn_summary.token_usage = extract_agent_token_usage(
            run_result.usage,
            responses_params.model,
            endpoint_path,
        )

        turn_summary.referenced_documents = deduplicate_referenced_documents(
            context.inline_rag_context.referenced_documents
            + turn_summary.referenced_documents
        )

        set_span_attributes(
            span,
            llm_inference_span_attributes(
                turn_summary,
                model_id,
                provider_id,
                inference_time,
            ),
        )

        if turn_summary.tool_calls:
            tool_names = [tc.name for tc in turn_summary.tool_calls]
            add_span_event(
                span,
                SpanEvents.TOOL_EXECUTION_COMPLETED,
                {"tool.calls": ", ".join(tool_names)},
            )

        add_span_event(span, SpanEvents.LLM_INFERENCE_COMPLETED)

        finish_reason = get_agent_finish_reason(run_result.response)
        if finish_reason != AgentFinishReason.SUCCESS:
            error_response = get_finish_reason_error(
                finish_reason, responses_params.model
            )
            yield serialize_event(
                ErrorStreamPayload.from_error_response(error_response),
                media_type,
            )

        turn_summary.rag_chunks = (
            context.inline_rag_context.rag_chunks + turn_summary.rag_chunks
        )


def serialize_event(
    payload: StreamEventPayload,
    media_type: str = MEDIA_TYPE_JSON,
) -> str:
    """Serialize an LLM stream payload (token, tool, turn complete) for the client."""
    if media_type == MEDIA_TYPE_JSON:
        return payload.serialize_json()
    return payload.serialize_text()


def _process_token(
    state: AgentTurnAccumulator,
    text: str,
) -> StreamEventPayload:
    """Append text to state and build a token stream payload.

    Args:
        state: Mutable dispatch reducer state.
        text: Token text to append and emit.

    Returns:
        Token stream payload containing the emitted token chunk.

    """
    state.text_parts.append(text)
    state.turn_summary.partial_tokens.append(text)
    payload = TokenStreamPayload.create(
        chunk_id=state.chunk_id,
        token=text,
    )
    state.chunk_id += 1
    state.turn_summary.next_chunk_id = state.chunk_id
    return payload


@singledispatch
def dispatch_stream_event(  # pylint: disable=useless-return
    event: AgentDispatchEvent,
    _state: AgentTurnAccumulator,
) -> Optional[StreamEventPayload]:
    """Map a pydantic-ai stream event to an SSE payload.

    Args:
        event: Agent stream event emitted by the runtime.
        _state: Mutable accumulator for stream processing.

    Returns:
        None when the event does not map to an SSE payload.

    """
    logger.debug("Ignoring event kind=%s", event.event_kind)

    return None


@dispatch_stream_event.register
def _(
    event: AgentRunResultEvent,
    state: AgentTurnAccumulator,
) -> Optional[StreamEventPayload]:
    """Handle final run result event and emit completion payload.

    Args:
        event: Final run result event.
        state: Mutable accumulator for stream processing.

    Returns:
        Completion stream payload.

    """
    state.run_result = event.result
    state.turn_summary.id = state.run_result.response.provider_response_id or ""
    if state.run_result.response.finish_reason == "content_filter":
        provider_details = state.run_result.response.provider_details or {}
        final_text = (
            provider_details.get("refusal_response") or DEFAULT_REFUSAL_RESPONSE
        )
    else:
        final_text = state.run_result.response.text or "".join(state.text_parts)

    payload = TurnCompleteStreamPayload.create(
        chunk_id=state.chunk_id,
        token=final_text,
    )
    state.chunk_id += 1
    state.turn_summary.next_chunk_id = state.chunk_id
    return payload


@dispatch_stream_event.register
def _(
    event: CompactionStartedEvent,
    state: AgentTurnAccumulator,
) -> Optional[StreamEventPayload]:
    """Announce that the compaction capability started compacting (LCORE-4693).

    Args:
        event: Start event the signalling compaction capability emitted.
        state: Mutable accumulator for stream processing.

    Returns:
        Compaction stream payload, the same body the pre-agent path sends.

    """
    logger.debug(
        "Compaction started: %d messages toward %d tokens",
        event.message_count,
        event.target_tokens,
    )
    return CompactionStreamPayload.create(conversation_id=state.conversation_id or "")


@dispatch_stream_event.register
def _(
    event: PartStartEvent,
    state: AgentTurnAccumulator,
) -> Optional[StreamEventPayload]:
    """Handle start of a model response part.

    Args:
        event: Part start event.
        state: Mutable accumulator for stream processing.

    Returns:
        Optional stream payload emitted at part start.

    """
    part = event.part
    if isinstance(part, TextPart):
        state.increment_round_if_pending()
        return _process_token(state, part.content)

    if isinstance(part, NativeToolReturnPart):
        if tool_result := process_native_tool_result(state, part):
            return ToolResultStreamPayload(data=tool_result)
        return None

    logger.debug("Ignoring part start kind=%s", part.part_kind)
    return None


@dispatch_stream_event.register
def _(
    event: PartDeltaEvent,
    state: AgentTurnAccumulator,
) -> Optional[StreamEventPayload]:
    """Handle incremental updates to a model response part.

    Args:
        event: Part delta event.
        state: Mutable accumulator for stream processing.

    Returns:
        Optional stream payload emitted for the delta.

    """
    delta = event.delta
    if isinstance(delta, TextPartDelta):
        return _process_token(state, delta.content_delta)

    logger.debug("Ignoring part delta kind=%s", delta.part_delta_kind)
    return None


@dispatch_stream_event.register
def _(
    event: PartEndEvent,
    state: AgentTurnAccumulator,
) -> Optional[StreamEventPayload]:
    """Handle completion of a model response part.

    Args:
        event: Part end event.
        state: Mutable accumulator for stream processing.

    Returns:
        Optional stream payload emitted at part end.

    """
    part = event.part
    if isinstance(part, TextPart):
        state.turn_summary.llm_response += (
            part.content or "".join(state.text_parts) + "\n\n"
        )
        state.text_parts.clear()
        return None

    if isinstance(part, NativeToolCallPart):
        if summary := process_native_tool_call(state, part):
            return ToolCallStreamPayload(data=summary)
        return None

    logger.debug("Ignoring part end kind=%s", part.part_kind)
    return None


@dispatch_stream_event.register
def _(
    event: FunctionToolCallEvent,
    state: AgentTurnAccumulator,
) -> Optional[StreamEventPayload]:
    """Handle function tool call event.

    Args:
        event: Function tool call event.
        state: Mutable accumulator for stream processing.

    Returns:
        Tool call stream payload or None.

    """
    if summary := process_function_tool_call(state, event.part):
        return ToolCallStreamPayload(data=summary)
    return None


@dispatch_stream_event.register
def _(
    event: FunctionToolResultEvent,
    state: AgentTurnAccumulator,
) -> Optional[StreamEventPayload]:
    """Handle function tool result event.

    Args:
        event: Function tool result event.
        state: Mutable accumulator for stream processing.

    Returns:
        Tool result stream payload or None.

    """
    part = event.part
    if not isinstance(part, ToolReturnPart):
        return None

    if result := process_function_tool_result(state, part):
        return ToolResultStreamPayload(data=result)
    return None
