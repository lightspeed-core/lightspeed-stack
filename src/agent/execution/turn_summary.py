"""Build a turn summary from a completed or cancelled agent run."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any, Optional

from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.run import AgentRunResult

from agent.types.settings import AgentSettings
from constants import DEFAULT_RAG_TOOL
from knowledge.types import KnowledgeMatch
from models.common.agents import AgentRunDeps, AgentTurnAccumulator
from models.common.turn_summary import (
    ToolCallSummary,
    ToolResultSummary,
    TurnSummary,
)
from responses.projector.classify import (
    ProjectedToolKind,
    classify_tool,
    mcp_tool_name,
)
from utils.agents.query import extract_agent_token_usage
from utils.referenced_documents import deduplicate_referenced_documents

type AgentRunOutcome = AgentRunResult[Any] | RunCancelled

_OUTCOME_STATUS: dict[str, str] = {
    "success": "success",
    "failed": "failure",
    "interrupted": "interrupted",
}


def enabled_knowledge_source_ids(settings: AgentSettings) -> list[str]:
    """Return enabled knowledge source ids for turn-summary RAG mapping."""
    return [source.id for source in settings.knowledge.sources if source.enabled]


def build_turn_summary(  # pylint: disable=too-many-arguments
    run: AgentRunOutcome,
    deps: AgentRunDeps,
    *,
    model_id: str,
    endpoint_path: str,
    vector_store_ids: list[str],
    rag_id_mapping: dict[str, str],
) -> TurnSummary:
    """Build a turn summary from a completed or cancelled agent run.

    Args:
        run: Completed agent run or a cancelled run with message history.
        deps: Per-run collector. Referenced documents and RAG chunks recorded
            during the run are copied onto the summary.
        model_id: Model identifier in provider/model format.
        endpoint_path: Endpoint path used for metric labeling.
        vector_store_ids: Vector store IDs stored on the turn accumulator.
        rag_id_mapping: Mapping from vector store IDs to user-facing source labels,
            stored on the turn accumulator.

    Returns:
        Turn summary with text, tools, RAG metadata, and token usage.

    """
    state = AgentTurnAccumulator(
        vector_store_ids=vector_store_ids,
        rag_id_mapping=rag_id_mapping,
        turn_summary=TurnSummary(),
    )

    for message in run.new_messages():
        if isinstance(message, ModelResponse):
            if message.text:
                state.turn_summary.llm_response = message.text
            for response_part in message.parts:
                if isinstance(response_part, ToolCallPart):
                    record_tool_call(state, response_part)
                elif isinstance(response_part, ToolReturnPart):
                    record_tool_result(state, response_part)
        elif isinstance(message, ModelRequest):
            for request_part in message.parts:
                if isinstance(request_part, ToolReturnPart):
                    record_tool_result(state, request_part)

    state.turn_summary.id = _run_id(run)
    state.turn_summary.referenced_documents = deduplicate_referenced_documents(
        [*deps.referenced_documents, *state.turn_summary.referenced_documents]
    )
    state.turn_summary.rag_chunks = [
        *deps.rag_chunks,
        *state.turn_summary.rag_chunks,
    ]
    state.turn_summary.token_usage = extract_agent_token_usage(
        run.usage,
        model_id,
        endpoint_path,
    )
    return state.turn_summary


def _run_id(run: AgentRunOutcome) -> str:
    """Return the agent run id, or empty when the run never started."""
    run_id = run.run_id
    return run_id or ""


def record_tool_call(
    state: AgentTurnAccumulator, part: ToolCallPart
) -> Optional[ToolCallSummary]:
    """Record a function tool call on the turn, skipping duplicate ids.

    Args:
        state: Mutable turn reducer state.
        part: Function tool call part from the agent.

    Returns:
        Tool call summary when recorded, otherwise None if already emitted.

    """
    if part.tool_call_id in state.emitted_tool_call_ids:
        return None
    state.increment_round_if_pending()
    summary = summarize_tool_call(part)
    state.emitted_tool_call_ids.add(summary.id)
    state.turn_summary.tool_calls.append(summary)
    return summary


def record_tool_result(
    state: AgentTurnAccumulator, part: ToolReturnPart
) -> Optional[ToolResultSummary]:
    """Record a function tool return on the turn, skipping denied duplicates.

    Args:
        state: Mutable turn reducer state.
        part: Function tool return part from the agent.

    Returns:
        Tool result summary when recorded, otherwise None if skipped.

    """
    if part.tool_call_id in state.emitted_tool_result_ids:
        return None
    if part.outcome == "denied":
        return None
    tool_result = summarize_tool_result(state, part)
    state.emitted_tool_result_ids.add(tool_result.id)
    state.turn_summary.tool_results.append(tool_result)
    state.round_increment_pending = True
    return tool_result


def summarize_tool_call(part: ToolCallPart) -> ToolCallSummary:
    """Map a function tool call onto the public query tool-call summary."""
    kind, _label = classify_tool(part.tool_name)
    args = part.args_as_dict()
    if kind is ProjectedToolKind.FILE_SEARCH:
        return ToolCallSummary(
            id=part.tool_call_id,
            name=DEFAULT_RAG_TOOL,
            args=args,
            type="file_search_call",
        )
    if kind is ProjectedToolKind.MCP:
        return ToolCallSummary(
            id=part.tool_call_id,
            name=mcp_tool_name(part.tool_name),
            args=args,
            type="mcp_call",
        )
    return ToolCallSummary(
        id=part.tool_call_id,
        name=part.tool_name,
        args=args,
        type="function_call",
    )


def summarize_tool_result(
    state: AgentTurnAccumulator, part: ToolReturnPart
) -> ToolResultSummary:
    """Map a function tool return onto the public query tool-result summary."""
    kind, _label = classify_tool(part.tool_name)
    status = _OUTCOME_STATUS.get(part.outcome, part.outcome)
    if kind is ProjectedToolKind.FILE_SEARCH:
        result_type = "file_search_call"
        content = _knowledge_result_content(part)
    elif kind is ProjectedToolKind.MCP:
        result_type = "mcp_call"
        content = part.model_response_str()
    else:
        result_type = "function_call_output"
        content = part.model_response_str()
    return ToolResultSummary(
        id=part.tool_call_id,
        status=status,
        content=content,
        type=result_type,
        round=state.tool_round,
    )


def _knowledge_result_content(part: ToolReturnPart) -> str:
    """Serialize search_knowledge matches for the tool-result payload."""
    matches = _knowledge_matches(part)
    if not matches:
        return part.model_response_str()
    return json.dumps([asdict(match) for match in matches])


def _knowledge_matches(part: ToolReturnPart) -> list[KnowledgeMatch]:
    """Return knowledge matches stored on a search_knowledge tool return."""
    content = part.content
    if not isinstance(content, list):
        return []
    return [item for item in content if isinstance(item, KnowledgeMatch)]
