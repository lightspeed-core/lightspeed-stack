"""Handler for A2A (Agent-to-Agent) protocol endpoints using Responses API."""

# pylint: disable=too-many-lines

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Mapping, MutableMapping
from datetime import UTC, datetime
from typing import Annotated, Any, Optional

from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.apps import A2AStarletteApplication
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.tasks import TaskStore
from a2a.server.tasks.task_updater import TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentProvider,
    AgentSkill,
    Artifact,
    Message,
    Part,
    TaskArtifactUpdateEvent,
    TaskState,
    TaskStatus,
    TaskStatusUpdateEvent,
)
from a2a.types import (
    TextPart as A2ATextPart,
)
from a2a.utils import new_agent_text_message, new_task
from fastapi import APIRouter, Depends, HTTPException, Request, status
from ogx_client import ApiException, AsyncOgxClient
from opentelemetry import trace
from pydantic_ai import Agent, AgentRunResultEvent
from pydantic_ai.exceptions import AgentRunError
from pydantic_ai.messages import (
    AgentStreamEvent,
    FunctionToolCallEvent,
    NativeToolCallPart,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
)
from pydantic_ai.run import AgentRunResult
from starlette.responses import Response, StreamingResponse

from a2a_storage import A2AContextStore, A2AStorageFactory
from app.endpoints.a2a_openapi import a2a_jsonrpc_responses
from authentication import get_auth_dependency
from authentication.interface import AuthTuple
from authorization.middleware import authorize
from client.ogx import AsyncOgxClientHolder
from configuration import configuration
from constants import ENDPOINT_PATH_A2A, MEDIA_TYPE_EVENT_STREAM
from log import get_logger
from models.api.requests import QueryRequest
from models.common.agents import AgentRunDeps, AgentTurnAccumulator
from models.common.responses.responses_api_params import ResponsesApiParams
from models.common.turn_summary import TurnSummary
from models.config import Action
from utils.a2a_evidence import A2AEvidenceContext, build_a2a_evidence
from utils.agents.error_handler import map_agent_inference_error
from utils.agents.streaming import dispatch_stream_event
from utils.blocked_turns import shield_refusal_of
from utils.conversation_compaction import apply_compaction_blocking
from utils.mcp.mcp_headers import McpHeaders, mcp_headers_dependency
from utils.otel_tracing import (
    SpanAttributes,
    SpanEvents,
    add_span_event,
    anonymize_value,
    set_span_attributes,
)
from utils.pending_turn import PendingTurn
from utils.pydantic_ai_helpers import build_agent, captured_output_items
from utils.query import extract_provider_and_model_from_model_id
from utils.responses import (
    extract_vector_store_ids_from_tools,
    prepare_responses_params,
)
from utils.shields import request_redactor
from utils.suid import normalize_conversation_id
from version import __version__

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)
router = APIRouter(tags=["a2a"])

auth_dependency = get_auth_dependency()


# -----------------------------
# Persistent State (multi-turn)
# -----------------------------
# Task store and context store are created lazily based on configuration.
# For multi-worker deployments, configure 'a2a_state' with 'sqlite' or 'postgres'
# to share state across workers.
_TASK_STORE: Optional[TaskStore] = None
_CONTEXT_STORE: Optional[A2AContextStore] = None


async def _get_task_store() -> TaskStore:
    """Get the A2A task store, creating it if necessary.

    Returns:
        TaskStore instance based on configuration.

    """
    global _TASK_STORE  # pylint: disable=global-statement
    if _TASK_STORE is None:
        _TASK_STORE = await A2AStorageFactory.create_task_store(configuration.a2a_state)
    return _TASK_STORE


async def _get_context_store() -> A2AContextStore:
    """Get the A2A context store, creating it if necessary.

    Returns:
        A2AContextStore instance based on configuration.

    """
    global _CONTEXT_STORE  # pylint: disable=global-statement
    if _CONTEXT_STORE is None:
        _CONTEXT_STORE = await A2AStorageFactory.create_context_store(
            configuration.a2a_state
        )
    return _CONTEXT_STORE


def _build_a2a_parts_from_agent_result(
    run_result: Optional[AgentRunResult[str]],
    accumulated_text: list[str],
) -> list[Part]:
    """Convert a pydantic-ai agent run result to A2A Parts.

    Prefers the authoritative text from the agent result, falling back to
    the text accumulated from stream deltas — same pattern as
    ``utils/agents/streaming.py:429``.

    Parameters:
        run_result: Completed agent run result, or None if no result event arrived.
        accumulated_text: Text parts accumulated during streaming.

    Returns:
        List of A2A Part objects for the final artifact.

    """
    if run_result is not None:
        final_text = run_result.response.text or "".join(accumulated_text)
    else:
        final_text = "".join(accumulated_text)
    if not final_text:
        return []
    return [Part(root=A2ATextPart(text=final_text))]


def _record_model_span(span: trace.Span, model_id: str) -> None:
    """Set LLM model and provider attributes on a span.

    Parameters:
        span: The active OpenTelemetry span.
        model_id: Full model identifier in "provider/model" format.

    """
    provider_id, bare_model_id = extract_provider_and_model_from_model_id(model_id)
    set_span_attributes(
        span,
        {
            SpanAttributes.LLM_MODEL_ID: bare_model_id,
            SpanAttributes.LLM_PROVIDER_ID: provider_id,
        },
    )


def _record_execution_span(
    span: trace.Span,
    tool_call_names: list[str],
    run_result: Optional[AgentRunResult[str]],
    compacted: bool,
    inference_time: float,
) -> None:
    """Record tool-call metrics, token usage, and output on an a2a.execute span.

    Parameters:
        span: The active OpenTelemetry span.
        tool_call_names: Tool names collected during streaming.
        run_result: Completed agent run result, or None.
        compacted: Whether the turn used compacted conversation context.
        inference_time: Request processing duration in seconds.

    """
    if tool_call_names:
        set_span_attributes(
            span,
            {
                SpanAttributes.TOOL_CALLS_COUNT: len(tool_call_names),
                SpanAttributes.TOOL_CALLS_NAMES: ",".join(sorted(set(tool_call_names))),
            },
        )
        add_span_event(span, SpanEvents.TOOL_EXECUTION_COMPLETED)

    if run_result is not None:
        usage = run_result.usage
        set_span_attributes(
            span,
            {
                SpanAttributes.LLM_USAGE_INPUT_TOKENS: usage.input_tokens,
                SpanAttributes.LLM_USAGE_OUTPUT_TOKENS: usage.output_tokens,
            },
        )
        add_span_event(span, SpanEvents.LLM_INFERENCE_COMPLETED)

        output_text = run_result.response.text
        if output_text:
            span.set_attribute(SpanAttributes.OUTPUT, output_text)

    span.set_attribute(SpanAttributes.COMPACTED, compacted)
    span.set_attribute(SpanAttributes.INFERENCE_TIME, inference_time)


async def _compact_a2a_request(
    client: AsyncOgxClient,
    responses_params: ResponsesApiParams,
) -> tuple[ResponsesApiParams, PendingTurn]:
    """Compact the conversation of an A2A request if it nears the context window.

    A2A is not a browser SSE stream, so no progress event is emitted; the
    blocking variant summarizes inline before the call. No conversation cache
    is passed: the A2A executor has no resolved user_id for the
    (user_id, conversation_id) cache key, so A2A runs in marker-only mode
    (additive summaries, no persisted fold).

    Parameters:
        client: OGX client.
        responses_params: Prepared Responses API parameters.

    Returns:
        The parameters to send, and the pending turn of the request, which
        stores the turn when OGX does not (LCORE-3908).

    """
    compaction = await apply_compaction_blocking(
        client,
        responses_params,
        configuration.inference,
        configuration.compaction,
        endpoint_path=ENDPOINT_PATH_A2A,
        redact=request_redactor(configuration.shields),
    )
    return compaction.params, PendingTurn.for_request(
        client, compaction.params, compaction.original_input
    )


async def _persist_compacted_a2a_turn(
    turn: PendingTurn,
    agent: Any,
    run_result: Optional[AgentRunResult[str]],
    task_id: str,
) -> None:
    """Append a completed compacted A2A turn to the conversation (LCORE-3883).

    In compacted mode the ``conversation`` parameter is not sent, so OGX does
    not store the turn and lightspeed-stack must append it itself, keeping the
    recent-turn buffer and audit history intact for the next turn in this A2A
    context.

    Parameters:
        turn: The pending turn of the request. Nothing is written when OGX
            stores the turn itself.
        agent: The pydantic-ai agent whose model captured the output items.
        run_result: The result of the agent run. When a shield rejected the
            run, the turn is stored as a blocked turn (LCORE-3788).
        task_id: A2A task identifier, used for error reporting.

    """
    try:
        await turn.store_agent_turn(
            captured_output_items(agent), shield_refusal_of(run_result)
        )
    except Exception:  # pylint: disable=broad-except
        # The caller already has its answer; the cost of the failure is that the
        # next turn in this context loses this one.
        logger.exception(
            "Failed to append compacted turn to conversation for A2A task %s",
            task_id,
        )


class TaskResultAggregator:
    """Aggregates the task status updates and provides the final task state."""

    def __init__(self) -> None:
        """Initialize the task result aggregator with default state."""
        self._task_state: TaskState = TaskState.working
        self._task_status_message: Optional[Message] = None

    def process_event(
        self, event: TaskStatusUpdateEvent | TaskArtifactUpdateEvent | Any
    ) -> None:
        """
        Process an event from the agent run and detect signals about the task status.

        Priority of task state (highest to lowest):
        - failed
        - auth_required
        - input_required
        - working

        Args:
            event: The event to process

        """
        if isinstance(event, TaskStatusUpdateEvent):
            if event.status.state == TaskState.failed:
                self._task_state = TaskState.failed
                self._task_status_message = event.status.message
            elif (
                event.status.state == TaskState.auth_required
                and self._task_state != TaskState.failed
            ):
                self._task_state = TaskState.auth_required
                self._task_status_message = event.status.message
            elif (
                event.status.state == TaskState.input_required
                and self._task_state not in (TaskState.failed, TaskState.auth_required)
            ):
                self._task_state = TaskState.input_required
                self._task_status_message = event.status.message
            elif self._task_state == TaskState.working:
                # Keep tracking the working message/status
                self._task_status_message = event.status.message

            # Ensure the stream always sees "working" state for intermediate updates
            # unless it's already terminal in the event flow (which we control via
            # generator). This prevents premature terminationby clients listening to the stream.
            if not event.final:
                event.status.state = TaskState.working

    @property
    def task_state(self) -> TaskState:
        """Return the current task state."""
        return self._task_state

    @property
    def task_status_message(self) -> Optional[Message]:
        """Return the current task status message."""
        return self._task_status_message


def _build_evidence_context(
    responses_params: ResponsesApiParams,
) -> A2AEvidenceContext:
    """Build evidence accumulation settings for an A2A request.

    Args:
        responses_params: Prepared parameters for the Responses API request.

    Returns:
        Context used to accumulate references and build artifact evidence.

    """
    tools = responses_params.tools or []
    return A2AEvidenceContext(
        vector_store_ids=extract_vector_store_ids_from_tools(tools),
        rag_id_mapping=configuration.rag_id_mapping,
        has_rag_tool=any(
            getattr(tool, "type", None) == "file_search" for tool in tools
        ),
        has_mcp_connector=any(getattr(tool, "type", None) == "mcp" for tool in tools),
        document_limit=configuration.rag.retrieval.tool.max_chunks,
    )


# -----------------------------
# Agent Executor Implementation
# -----------------------------
class A2AAgentExecutor(AgentExecutor):
    """Agent Executor for A2A using OGX Responses API.

    This executor implements the A2A AgentExecutor interface and handles
    routing queries to the LLM backend using the Responses API.
    """

    def __init__(
        self,
        auth_token: str,
        mcp_headers: Optional[McpHeaders] = None,
        request_headers: Optional[Mapping[str, str]] = None,
    ):
        """Initialize the A2A agent executor.

        Args:
            auth_token: Authentication token for the request
            mcp_headers: MCP headers for context propagation
            request_headers: Incoming HTTP request headers for allowlist propagation

        """
        self.auth_token: str = auth_token
        self.mcp_headers: McpHeaders = mcp_headers or {}
        self.request_headers: Optional[Mapping[str, str]] = request_headers
        self._run_result: Optional[AgentRunResult[str]] = None
        self._tool_call_names: list[str] = []

    async def execute(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        """Execute the agent with the given context and send results to the event queue.

        Args:
            context: The request context containing user input and metadata
            event_queue: Queue for sending response events

        """
        if not context.message:
            raise ValueError("A2A request must have a message")

        task_id = context.task_id or ""
        context_id = context.context_id or ""
        # for new task, create a task submitted event
        if not context.current_task:
            # Set context_id on message so new_task preserves it
            if context_id and context.message:
                logger.debug(
                    "Setting context_id %s on message for A2A contextId %s",
                    context_id,
                    context.message.message_id,
                )
                context.message.context_id = context_id
            task = new_task(context.message)
            await event_queue.enqueue_event(task)
            task_id = task.id
            context_id = task.context_id
        task_updater = TaskUpdater(event_queue, task_id, context_id)

        # Process the task with streaming
        try:
            await self._process_task_streaming(
                context, task_updater, task_id, context_id
            )
        except Exception as e:  # pylint: disable=broad-exception-caught
            logger.error("Error handling A2A request: %s", e, exc_info=True)
            try:
                await task_updater.update_status(
                    TaskState.failed,
                    message=new_agent_text_message(str(e)),
                    final=True,
                )
            except Exception as enqueue_error:  # pylint: disable=broad-exception-caught
                logger.error(
                    "Failed to publish failure event: %s", enqueue_error, exc_info=True
                )

    async def _process_task_streaming(  # pylint: disable=too-many-locals,too-many-statements
        self,
        context: RequestContext,
        task_updater: TaskUpdater,
        task_id: str,
        context_id: str,
    ) -> None:
        """Process the task with streaming updates using Responses API.

        Args:
            context: The request context
            task_updater: Task updater for sending events
            task_id: The task ID to use for this execution
            context_id: The context ID to use for this execution

        """
        if not task_id or not context_id:
            raise ValueError("Task ID and Context ID are required")

        with tracer.start_as_current_span("a2a.execute") as span:
            span.set_attribute(SpanAttributes.SESSION_ID, context_id)
            started_at = datetime.now(UTC)

            # Extract user input using SDK utility
            user_input = context.get_user_input()
            if not user_input:
                await task_updater.update_status(
                    TaskState.input_required,
                    message=new_agent_text_message(
                        "No input received. Please provide your input.",
                        context_id=context_id,
                        task_id=task_id,
                    ),
                    final=True,
                )
                return

            span.set_attribute(SpanAttributes.INPUT, user_input)
            preview = user_input[:200] + ("..." if len(user_input) > 200 else "")
            logger.info("Processing A2A request: %s", preview)

            # Extract routing metadata from A2A message context.
            # Supported metadata fields (see docs/a2a_protocol.md for details):
            #   - model: LLM model to use (e.g., "gpt-4", "llama3.1")
            #   - provider: LLM provider to use (e.g., "openai", "watsonx")
            #   - vector_store_ids: list of vector store IDs for RAG queries
            metadata = context.message.metadata if context.message else {}

            # Resolve conversation_id from A2A contextId for multi-turn
            context_store = await _get_context_store()
            conversation_id = await context_store.get(context_id)
            logger.info(
                "A2A contextId %s maps to conversation_id %s",
                context_id,
                conversation_id,
            )

            # Build internal query request (conversation_id may be None for first turn)
            query_request = QueryRequest(
                query=user_input,
                conversation_id=conversation_id,
                model=metadata.get("model") if metadata else None,
                provider=metadata.get("provider") if metadata else None,
                system_prompt=None,
                attachments=None,
                no_tools=False,
                generate_topic_summary=True,
                media_type=None,
                vector_store_ids=(
                    metadata.get("vector_store_ids") if metadata else None
                ),
                shield_ids=None,
                solr=None,
                okp_products=None,
            )

            # Get LLM client and select model
            client = AsyncOgxClientHolder().get_client()
            try:
                responses_params = await prepare_responses_params(
                    client,
                    query_request,
                    None,
                    self.auth_token,
                    self.mcp_headers,
                    stream=True,
                    store=True,
                    request_headers=self.request_headers,
                )
                responses_params, turn = await _compact_a2a_request(
                    client, responses_params
                )

                _record_model_span(span, responses_params.model)
                agent = build_agent(
                    client,
                    responses_params,
                    configuration,
                    shields=query_request.shield_ids,
                )
                run_deps = AgentRunDeps()
                evidence_context = _build_evidence_context(responses_params)
            except (
                AgentRunError,
                ApiException,
                RuntimeError,
            ) as e:
                error_response = map_agent_inference_error(e, query_request.model or "")
                logger.error("Error preparing A2A agent: %s", str(e), exc_info=True)
                await task_updater.update_status(
                    TaskState.failed,
                    message=new_agent_text_message(
                        error_response.detail.response,
                        context_id=context_id,
                        task_id=task_id,
                    ),
                    final=True,
                )
                return

            # Persist conversation_id for next turn in same A2A context
            conversation_id = conversation_id or normalize_conversation_id(
                responses_params.conversation
            )
            if conversation_id:
                await context_store.set(context_id, conversation_id)
                logger.info(
                    "Persisted conversation_id %s for A2A contextId %s",
                    conversation_id,
                    context_id,
                )

            # Initialize result aggregator
            aggregator = TaskResultAggregator()
            event_queue = task_updater.event_queue

            # Emit working status with metadata before processing stream
            await event_queue.enqueue_event(
                TaskStatusUpdateEvent(
                    task_id=task_id,
                    status=TaskStatus(
                        state=TaskState.working,
                        timestamp=datetime.now(UTC).isoformat(),
                    ),
                    context_id=context_id,
                    final=False,
                    metadata={
                        "model": responses_params.model,
                        "conversation_id": conversation_id,
                    },
                )
            )

            # Run the pydantic-ai agent and convert stream events to A2A events.
            prompt = user_input
            self._tool_call_names = []
            try:
                async for a2a_event in self._convert_stream_to_events(
                    agent,
                    run_deps,
                    prompt,
                    task_id,
                    context_id,
                    evidence_context=evidence_context,
                    conversation_id=conversation_id,
                ):
                    aggregator.process_event(a2a_event)
                    await event_queue.enqueue_event(a2a_event)
            except (
                AgentRunError,
                ApiException,
                RuntimeError,
            ) as e:
                error_response = map_agent_inference_error(e, responses_params.model)
                logger.error("Error during A2A agent run: %s", str(e), exc_info=True)
                await task_updater.update_status(
                    TaskState.failed,
                    message=new_agent_text_message(
                        error_response.detail.response,
                        context_id=context_id,
                        task_id=task_id,
                    ),
                    final=True,
                )
                return

            await _persist_compacted_a2a_turn(turn, agent, self._run_result, task_id)
            turn.ensure_settled()

            _record_execution_span(
                span,
                self._tool_call_names,
                self._run_result,
                # compacted mode: the conversation parameter was not sent
                responses_params.omit_conversation,
                (datetime.now(UTC) - started_at).total_seconds(),
            )

            # Publish the final task result event
            if aggregator.task_state == TaskState.working:
                await task_updater.update_status(
                    TaskState.completed,
                    timestamp=datetime.now(UTC).isoformat(),
                    final=True,
                )
            else:
                await task_updater.update_status(
                    aggregator.task_state,
                    message=aggregator.task_status_message,
                    timestamp=datetime.now(UTC).isoformat(),
                    final=True,
                )

    async def _convert_stream_to_events(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        agent: Agent[AgentRunDeps, str],
        run_deps: AgentRunDeps,
        prompt: str,
        task_id: str,
        context_id: str,
        evidence_context: A2AEvidenceContext,
        conversation_id: Optional[str] = None,
    ) -> AsyncIterator[Any]:
        """Run an agent and convert stream events to A2A events.

        Parameters:
            agent: Pydantic-ai Agent to execute.
            run_deps: Per-run deps passed to ``run_stream_events``.
            prompt: User input text.
            task_id: The task ID for this execution.
            context_id: The context ID for this execution.
            conversation_id: The conversation ID for this A2A context.
            evidence_context: Evidence accumulation settings for the task.

        Yields:
            A2A events (TaskStatusUpdateEvent or TaskArtifactUpdateEvent)

        """
        if not task_id or not context_id:
            raise ValueError("Task ID and Context ID are required")

        artifact_id = str(uuid.uuid4())
        text_parts: list[str] = []
        accumulator = AgentTurnAccumulator(
            vector_store_ids=evidence_context.vector_store_ids,
            rag_id_mapping=evidence_context.rag_id_mapping,
            turn_summary=TurnSummary(),
            conversation_id=conversation_id,
        )

        async with agent.run_stream_events(
            prompt,
            conversation_id=conversation_id,
            deps=run_deps,
        ) as stream:
            async for event in stream:
                dispatch_stream_event(event, accumulator)
                if isinstance(event, AgentRunResultEvent):
                    self._run_result = accumulator.run_result
                    continue
                if isinstance(event, FunctionToolCallEvent):
                    self._tool_call_names.append(event.part.tool_name)
                elif isinstance(event, PartEndEvent) and isinstance(
                    event.part, NativeToolCallPart
                ):
                    self._tool_call_names.append(event.part.tool_name)
                a2a_event = self._dispatch_agent_event(
                    event, task_id, context_id, text_parts, artifact_id
                )
                if a2a_event is not None:
                    yield a2a_event

        yield TaskArtifactUpdateEvent(
            task_id=task_id,
            last_chunk=True,
            context_id=context_id,
            artifact=Artifact(
                artifact_id=artifact_id,
                parts=_build_a2a_parts_from_agent_result(
                    accumulator.run_result, text_parts
                ),
                metadata={
                    "conversation_id": str(conversation_id or ""),
                    "evidence": build_a2a_evidence(
                        accumulator.turn_summary.referenced_documents,
                        captured_output_items(agent),
                        evidence_context,
                    ).model_dump(mode="json", exclude_none=True),
                },
            ),
        )

    def _dispatch_agent_event(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        event: AgentStreamEvent | AgentRunResultEvent,
        task_id: str,
        context_id: str,
        text_parts: list[str],
        artifact_id: str,
    ) -> Optional[TaskStatusUpdateEvent]:
        """Map a single pydantic-ai stream event to an A2A status update.

        Parameters:
            event: Pydantic-ai stream event.
            task_id: The task ID for this execution.
            context_id: The context ID for this execution.
            text_parts: Mutable list accumulating text deltas.
            artifact_id: Artifact ID (unused here, reserved for future use).

        Returns:
            A2A TaskStatusUpdateEvent, or None if the event is not mapped.

        """
        _ = artifact_id

        if isinstance(event, PartStartEvent):
            if isinstance(event.part, TextPart):
                text_parts.append(event.part.content)
                return self._text_status_event(event.part.content, task_id, context_id)

        elif isinstance(event, PartDeltaEvent):
            if isinstance(event.delta, TextPartDelta):
                text_parts.append(event.delta.content_delta)
                return self._text_status_event(
                    event.delta.content_delta, task_id, context_id
                )

        elif isinstance(event, FunctionToolCallEvent):
            return TaskStatusUpdateEvent(
                task_id=task_id,
                status=TaskStatus(
                    state=TaskState.working,
                    message=new_agent_text_message(
                        f"Tool call: {event.part.tool_call_id} ({event.part.tool_name})",
                        context_id=context_id,
                        task_id=task_id,
                    ),
                    timestamp=datetime.now(UTC).isoformat(),
                ),
                context_id=context_id,
                final=False,
            )

        elif isinstance(event, PartEndEvent):
            if isinstance(event.part, NativeToolCallPart):
                return TaskStatusUpdateEvent(
                    task_id=task_id,
                    status=TaskStatus(
                        state=TaskState.working,
                        message=new_agent_text_message(
                            f"Tool call: {event.part.tool_call_id} ({event.part.tool_name})",
                            context_id=context_id,
                            task_id=task_id,
                        ),
                        timestamp=datetime.now(UTC).isoformat(),
                    ),
                    context_id=context_id,
                    final=False,
                )

        # AgentRunResultEvent and other events are not mapped to status updates.
        return None

    def _text_status_event(
        self,
        text: str,
        task_id: str,
        context_id: str,
    ) -> TaskStatusUpdateEvent:
        """Build a working-status A2A event carrying a text delta.

        Parameters:
            text: The text delta content.
            task_id: The task ID.
            context_id: The context ID.

        Returns:
            TaskStatusUpdateEvent with the text delta.

        """
        return TaskStatusUpdateEvent(
            task_id=task_id,
            status=TaskStatus(
                state=TaskState.working,
                message=new_agent_text_message(
                    text,
                    context_id=context_id,
                    task_id=task_id,
                ),
                timestamp=datetime.now(UTC).isoformat(),
            ),
            context_id=context_id,
            final=False,
        )

    async def cancel(
        self,
        context: RequestContext,  # pylint: disable=unused-argument
        event_queue: EventQueue,  # pylint: disable=unused-argument
    ) -> None:
        """Handle task cancellation.

        Args:
            context: The request context
            event_queue: Queue for sending cancellation events

        Raises:
            NotImplementedError: Task cancellation is not currently supported

        """
        logger.info("Cancellation requested but not currently supported")
        raise NotImplementedError("Task cancellation not currently supported")


# -----------------------------
# Agent Card Configuration
# -----------------------------
def get_lightspeed_agent_card() -> AgentCard:
    """
    Generate the A2A Agent Card for Lightspeed.

    If agent_card_path is configured, loads the agent card from the YAML file.
    Otherwise, uses default hardcoded values.

    Returns:
        AgentCard: The agent card describing Lightspeed's capabilities.

    """
    # Get base URL from configuration or construct it
    service_config = configuration.service_configuration
    base_url = (
        service_config.base_url
        if service_config.base_url is not None
        else "http://localhost:8080"
    )

    if not configuration.customization:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Customization configuration not found",
        )

    if not configuration.customization.agent_card_config:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Agent card configuration not found",
        )

    config = configuration.customization.agent_card_config

    # Parse skills from config
    skills = [
        AgentSkill(
            id=skill.get("id"),
            name=skill.get("name"),
            description=skill.get("description"),
            tags=skill.get("tags", []),
            input_modes=skill.get("inputModes", []),
            output_modes=skill.get("outputModes", []),
            examples=skill.get("examples", []),
        )
        for skill in config.get("skills", [])
    ]

    # Parse provider from config
    provider_config = config.get("provider", {})
    provider = AgentProvider(
        organization=provider_config.get("organization", ""),
        url=provider_config.get("url", ""),
    )

    # Parse capabilities from config
    capabilities_config = config.get("capabilities", {})
    capabilities = AgentCapabilities(
        streaming=capabilities_config.get("streaming", True),
        push_notifications=capabilities_config.get("pushNotifications", False),
        state_transition_history=capabilities_config.get(
            "stateTransitionHistory", False
        ),
    )

    return AgentCard(
        name=config.get("name", "Lightspeed AI Assistant"),
        description=config.get("description", ""),
        version=__version__,
        url=f"{base_url}/a2a",
        documentation_url=f"{base_url}/docs",
        provider=provider,
        skills=skills,
        default_input_modes=config.get("defaultInputModes", ["text/plain"]),
        default_output_modes=config.get("defaultOutputModes", ["text/plain"]),
        capabilities=capabilities,
        protocol_version=config.get("protocolVersion", "0.3.0"),
        security=config.get("security", [{"bearer": []}]),
        security_schemes=config.get("security_schemes", {}),
    )


# -----------------------------
# FastAPI Endpoints
# -----------------------------
@router.get("/.well-known/agent.json", response_model=AgentCard)
@router.get("/.well-known/agent-card.json", response_model=AgentCard)
async def get_agent_card(  # pylint: disable=unused-argument
    auth: Annotated[AuthTuple, Depends(auth_dependency)],
) -> AgentCard:
    """
    Serve the A2A Agent Card at the well-known location.

    This endpoint provides the agent card that describes Lightspeed's
    capabilities according to the A2A protocol specification.

    ### Parameters:
    - auth: Authentication tuple from the auth dependency (used by middleware).

    ### Raises:
    - HTTPException: with status 500 and a detail object containing `response`
      and `cause` when service configuration is wrong or incomplete.
    - HTTPException: with status 503 and a detail object containing `response`
      and `cause` when unable to connect to OGX.

    ### Returns:
    - AgentCard: The agent card describing this agent's capabilities.
    """
    try:
        logger.info("Serving A2A Agent Card")
        agent_card = get_lightspeed_agent_card()
        logger.info("Agent Card URL: %s", agent_card.url)
        logger.info(
            "Agent Card capabilities: streaming=%s", agent_card.capabilities.streaming
        )
        return agent_card
    except Exception as exc:
        logger.error("Error serving A2A Agent Card: %s", str(exc))
        raise


async def _create_a2a_app(
    auth_token: str,
    mcp_headers: McpHeaders,
    request_headers: Optional[Mapping[str, str]] = None,
) -> Any:
    """Create an A2A Starlette application instance with auth context.

    Args:
        auth_token: Authentication token for the request
        mcp_headers: MCP headers for context propagation
        request_headers: Incoming HTTP request headers for allowlist propagation

    Returns:
        A2A Starlette ASGI application

    """
    agent_executor = A2AAgentExecutor(
        auth_token=auth_token,
        mcp_headers=mcp_headers,
        request_headers=request_headers,
    )
    task_store = await _get_task_store()

    request_handler = DefaultRequestHandler(
        agent_executor=agent_executor,
        task_store=task_store,
    )

    a2a_app = A2AStarletteApplication(
        agent_card=get_lightspeed_agent_card(),
        http_handler=request_handler,
    )

    return a2a_app.build()


@router.post(
    "/a2a",
    response_model=None,
    responses=a2a_jsonrpc_responses,
    operation_id="handle_a2a_jsonrpc_a2a_post",
    summary="Handle A2A JSON-RPC POST",
    description=(
        "Handle POST on /a2a for A2A JSON-RPC requests following the A2A protocol specification."
    ),
)
@authorize(Action.A2A_JSONRPC)
async def handle_a2a_jsonrpc_post(
    request: Request,
    auth: Annotated[AuthTuple, Depends(auth_dependency)],
    mcp_headers: McpHeaders = Depends(mcp_headers_dependency),
) -> Response | StreamingResponse:
    """Serve A2A JSON-RPC over HTTP POST on ``/a2a``.

    Thin wrapper that delegates to ``_handle_a2a_jsonrpc``, keeping the route and
    its OpenAPI operation metadata apart from the processing path.

    ### Parameters:
    - request: Incoming ASGI/FastAPI request (body, scope, headers).
    - auth: Resolved authentication tuple from ``auth_dependency`` (user
      identity and bearer token used to build the per-request A2A app).
    - mcp_headers: MCP-related headers from ``mcp_headers_dependency``, forwarded
      into the A2A executor for downstream tool/context propagation.

    ### Raises:
    - HTTPException: with status 401 for unauthorized access.
    - HTTPException: with status 403 if permission is denied.
    - HTTPException: with status 503 and a detail object containing `response`
      and `cause` when unable to connect to OGX.

    ### Returns:
    - ``Response`` with the full buffered JSON-RPC (or HTTP)
      payload when the request is non-streaming, or
      ``StreamingResponse`` (SSE) when the JSON-RPC method is
      ``message/stream`` and chunks are streamed to the client.
      Error conditions are generally expressed as JSON-RPC or HTTP
      responses rather than by raising from this wrapper.

    """
    return await _handle_a2a_jsonrpc(request, auth, mcp_headers)


async def _handle_a2a_jsonrpc(  # pylint: disable=too-many-locals,too-many-statements
    request: Request,
    auth: AuthTuple,
    mcp_headers: McpHeaders,
) -> Response | StreamingResponse:
    """
    Handle A2A JSON-RPC requests following the A2A protocol specification.

    This endpoint uses the DefaultRequestHandler from the A2A SDK to handle
    all JSON-RPC requests including message/send, message/stream, etc.

    The A2A SDK application is created per-request to include authentication
    context while still leveraging FastAPI's authorization middleware.

    Automatically detects streaming requests (message/stream JSON-RPC method)
    and returns a StreamingResponse to enable real-time chunk delivery.

    Args:
        request: FastAPI request object
        auth: Authentication tuple
        mcp_headers: MCP headers for context propagation

    Returns:
        JSON-RPC response or streaming response

    """
    logger.debug("A2A endpoint called: %s %s", request.method, request.url.path)

    # Extract auth token from AuthTuple
    # AuthTuple format: (user_id, username, roles, token, ...)
    try:
        auth_token = auth[3] if len(auth) > 3 else ""
    except (IndexError, TypeError):
        logger.warning("Failed to extract auth token from auth tuple")
        auth_token = ""

    # Create A2A app with auth context
    a2a_app = await _create_a2a_app(auth_token, mcp_headers, request.headers)

    # Detect if this is a streaming request by checking the JSON-RPC method
    is_streaming_request = False
    rpc_method = ""
    rpc_request_id = ""
    body = b""
    try:
        # Read and parse the request body to check the method
        body = await request.body()
        logger.debug("A2A request body size: %d bytes", len(body))
        if body:
            try:
                rpc_request = json.loads(body)
                # Check if the method is message/stream
                rpc_method = rpc_request.get("method", "")
                rpc_request_id = str(rpc_request.get("id", ""))
                is_streaming_request = rpc_method == "message/stream"
                logger.info(
                    "A2A request method: %s, streaming: %s",
                    rpc_method,
                    is_streaming_request,
                )
            except (json.JSONDecodeError, AttributeError) as e:
                logger.warning(
                    "Could not parse A2A request body for method detection: %s", str(e)
                )
    except Exception as e:  # pylint: disable=broad-except  # noqa: BLE001
        logger.error("Error detecting streaming request: %s", str(e))

    with tracer.start_as_current_span("a2a.dispatch") as span:
        set_span_attributes(
            span,
            {
                SpanAttributes.A2A_RPC_METHOD: rpc_method,
                SpanAttributes.A2A_REQUEST_ID: rpc_request_id if rpc_request_id else "",
                SpanAttributes.USER_ID: anonymize_value(auth[0]) if auth[0] else "",
            },
        )
        add_span_event(span, SpanEvents.A2A_DISPATCH_START)

        # Setup scope for A2A app
        scope = dict(request.scope)
        scope["path"] = "/"  # A2A app expects root path

        # We need to re-provide the body since we already read it
        body_sent = False

        async def receive() -> MutableMapping[str, Any]:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": body, "more_body": False}

            # After sending body once, delegate to original receive
            # This prevents infinite loops - the original receive() will block/disconnect properly
            return await request.receive()

        if is_streaming_request:
            # Streaming mode: Forward chunks to client as they arrive
            logger.info("Handling A2A streaming request")

            # Create queue for passing chunks from ASGI app to response generator
            chunk_queue: asyncio.Queue[Optional[bytes]] = asyncio.Queue()

            async def streaming_send(message: dict[str, Any]) -> None:
                """Send callback that queues chunks for streaming."""
                if message["type"] == "http.response.body":
                    body_chunk = message.get("body", b"")
                    if body_chunk:
                        await chunk_queue.put(body_chunk)
                    # Signal end of stream if no more body
                    if not message.get("more_body", False):
                        logger.debug("Streaming: End of stream signaled")
                        await chunk_queue.put(None)

            # Run the A2A app in a background task
            async def run_a2a_app() -> None:
                """Run A2A app and handle any errors."""
                try:
                    logger.debug("Streaming: Starting A2A app execution")
                    await a2a_app(scope, receive, streaming_send)
                    logger.debug("Streaming: A2A app execution completed")
                except Exception as exc:  # pylint: disable=broad-except
                    logger.error(
                        "Error in A2A app during streaming: %s",
                        str(exc),
                        exc_info=True,
                    )
                    await chunk_queue.put(None)  # Signal end even on error

            # Start the A2A app task
            app_task = asyncio.create_task(run_a2a_app())

            async def response_generator() -> AsyncIterator[bytes]:
                """Generate chunks from the queue for streaming response."""
                chunk_count = 0
                try:
                    while True:
                        # Get chunk from queue with timeout to prevent hanging
                        try:
                            chunk = await asyncio.wait_for(
                                chunk_queue.get(), timeout=300.0
                            )
                        except TimeoutError:
                            logger.error("Timeout waiting for chunk from A2A app")
                            break

                        if chunk is None:
                            # End of stream
                            logger.debug(
                                "Streaming: Stream ended after %d chunks", chunk_count
                            )
                            break
                        chunk_count += 1
                        logger.debug("Chunk sent to A2A client: %s", str(chunk))
                        yield chunk
                finally:
                    # Ensure the app task is cleaned up
                    if not app_task.done():
                        app_task.cancel()
                        try:
                            await app_task
                        except asyncio.CancelledError:
                            pass

            # Return streaming response immediately
            # The status code and headers will be determined by the first chunk
            # We can't wait for the response to start because that would cause a deadlock:
            # the ASGI app won't send data until the client starts consuming
            logger.debug("Streaming: Returning StreamingResponse")

            add_span_event(span, SpanEvents.A2A_DISPATCH_END)

            # Return streaming response with SSE content type for A2A protocol
            return StreamingResponse(
                response_generator(),
                media_type=MEDIA_TYPE_EVENT_STREAM,
            )

        # Non-streaming mode: Buffer entire response
        logger.info("Handling A2A non-streaming request")

        response_started = False
        response_body = []
        status_code = 200
        headers = []

        async def buffering_send(message: dict[str, Any]) -> None:
            nonlocal response_started, status_code, headers
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                headers = message.get("headers", [])
            elif message["type"] == "http.response.body":
                response_body.append(message.get("body", b""))

        await a2a_app(scope, receive, buffering_send)

        add_span_event(span, SpanEvents.A2A_DISPATCH_END)

        # Return the response from A2A app
        return Response(
            content=b"".join(response_body),
            status_code=status_code,
            headers={k.decode(): v.decode() for k, v in headers},
        )


@router.get("/a2a/health")
async def a2a_health_check() -> dict[str, str]:
    """
    Health check endpoint for A2A service.

    ### Parameters:
    - None

    ### Raises:
    - None

    ### Returns:
    - Dict with health status information.
    """
    return {
        "status": "healthy",
        "service": "lightspeed-a2a",
        "version": __version__,
        "a2a_sdk_version": "0.3.4",
        "timestamp": datetime.now(UTC).isoformat(),
    }
