"""Build a turn summary from a completed or cancelled agent run."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any, Optional
from urllib.parse import urlparse

from pydantic import AnyUrl, ValidationError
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
    RAGChunk,
    ReferencedDocument,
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
from utils.responses import resolve_source_for_result

type AgentRunOutcome = AgentRunResult[Any] | RunCancelled

_KNOWLEDGE_URL_KEYS: tuple[str, ...] = (
    "doc_url",
    "docs_url",
    "url",
    "link",
    "reference_url",
)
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
        deps: Per-run collector with inline RAG citations from capabilities.
        model_id: Model identifier in provider/model format.
        endpoint_path: Endpoint path used for metric labeling.
        vector_store_ids: Vector store IDs used for source mapping.
        rag_id_mapping: Mapping from vector store IDs to user-facing source labels.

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
    state.turn_summary.rag_chunks = [
        *deps.rag_chunks,
        *state.turn_summary.rag_chunks,
    ]
    state.turn_summary.referenced_documents = deduplicate_referenced_documents(
        [*deps.referenced_documents, *state.turn_summary.referenced_documents]
    )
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
        rag_chunks, referenced_documents = _knowledge_artifacts(state, part)
        state.turn_summary.rag_chunks.extend(rag_chunks)
        state.turn_summary.referenced_documents.extend(referenced_documents)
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


def artifacts_from_knowledge_matches(
    matches: list[KnowledgeMatch],
    *,
    vector_store_ids: list[str],
    rag_id_mapping: dict[str, str],
    seen_docs: Optional[set[tuple[str, str]]] = None,
) -> tuple[list[RAGChunk], list[ReferencedDocument]]:
    """Build RAG chunks and citations from knowledge search matches.

    Args:
        matches: Scored matches from inline or tool-mode knowledge search.
        vector_store_ids: Enabled knowledge source ids for source resolution.
        rag_id_mapping: Mapping from source ids to user-facing labels.
        seen_docs: Optional deduplication set for referenced documents.

    Returns:
        RAG chunks for every match with content, plus deduplicated citations.

    """
    chunks: list[RAGChunk] = []
    documents: list[ReferencedDocument] = []
    for match in matches:
        if not match.content:
            continue
        source = _knowledge_source(match, vector_store_ids, rag_id_mapping)
        chunks.append(
            RAGChunk(
                content=match.content,
                source=source,
                score=match.score,
                attributes=dict(match.metadata) or None,
            )
        )
        document = _citation_from_match(match, source)
        if document is None:
            continue
        if seen_docs is not None:
            key = (str(document.doc_url or ""), document.doc_title or "")
            if key in seen_docs:
                continue
            seen_docs.add(key)
        documents.append(document)
    return chunks, documents


def _knowledge_artifacts(
    state: AgentTurnAccumulator, part: ToolReturnPart
) -> tuple[list[RAGChunk], list[ReferencedDocument]]:
    """Build RAG chunks and citations from a search_knowledge return."""
    return artifacts_from_knowledge_matches(
        _knowledge_matches(part),
        vector_store_ids=state.vector_store_ids,
        rag_id_mapping=state.rag_id_mapping,
        seen_docs=state.seen_docs,
    )


def _knowledge_matches(part: ToolReturnPart) -> list[KnowledgeMatch]:
    """Return knowledge matches stored on a search_knowledge tool return."""
    content = part.content
    if not isinstance(content, list):
        return []
    return [item for item in content if isinstance(item, KnowledgeMatch)]


def _knowledge_source(
    match: KnowledgeMatch,
    vector_store_ids: list[str],
    rag_id_mapping: dict[str, str],
) -> Optional[str]:
    """Resolve the user-facing source label for a knowledge match."""
    metadata = match.metadata
    source = metadata.get("knowledge_source")
    if isinstance(source, str) and source:
        return source
    return resolve_source_for_result(dict(metadata), vector_store_ids, rag_id_mapping)


def _citation_from_match(
    match: KnowledgeMatch, source: Optional[str]
) -> Optional[ReferencedDocument]:
    """Build a referenced document from a knowledge match.

    BYOK chunks often carry ``document_id`` and ``filename`` without a title
    or HTTP URL; legacy inline RAG still emitted a citation in that case.
    """
    metadata = match.metadata
    title = _metadata_str(metadata, "title") or _metadata_str(metadata, "filename")
    doc_url = _url_from_match(match)
    document_id = _metadata_str(metadata, "document_id") or _metadata_str(
        metadata, "doc_id"
    )
    if not title and doc_url is None and not document_id:
        return None
    return ReferencedDocument(
        doc_title=title,
        doc_url=doc_url,
        source=source,
        document_id=document_id,
    )


def _url_from_match(match: KnowledgeMatch) -> Optional[AnyUrl]:
    """Return a citation URL from a match source or metadata."""
    if parsed := _parse_url(match.source):
        return parsed
    for key in _KNOWLEDGE_URL_KEYS:
        if parsed := _parse_url(_metadata_str(match.metadata, key)):
            return parsed
    return None


def _metadata_str(metadata: Mapping[str, object], key: str) -> Optional[str]:
    """Return a non-empty string metadata value."""
    value = metadata.get(key)
    return value if isinstance(value, str) and value else None


def _parse_url(value: Optional[str]) -> Optional[AnyUrl]:
    """Parse an absolute URI, ignoring values that are not URLs."""
    if not value:
        return None
    parsed = urlparse(value)
    if not parsed.scheme or not parsed.netloc:
        return None
    try:
        return AnyUrl(value)
    except ValidationError:
        return None
