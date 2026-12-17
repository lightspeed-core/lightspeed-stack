"""Tests for turn-summary construction from an agent run."""

from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pytest_mock import MockerFixture

from agent.execution.turn_summary import (
    artifacts_from_knowledge_matches,
    build_turn_summary,
    enabled_knowledge_source_ids,
)
from constants import DEFAULT_RAG_TOOL
from knowledge.types import KnowledgeMatch
from models.common.agents import AgentRunDeps
from models.common.turn_summary import RAGChunk, ReferencedDocument
from tests.unit.agent.execution.helpers import make_agent_run_outcome, make_prepared
from utils.token_counter import TokenCounter


def _patch_usage(mocker: MockerFixture) -> TokenCounter:
    """Stub token extraction used by build_turn_summary."""
    usage = TokenCounter(input_tokens=2, output_tokens=1)
    mocker.patch(
        "agent.execution.turn_summary.extract_agent_token_usage",
        return_value=usage,
    )
    return usage


def test_enabled_knowledge_source_ids_skips_disabled() -> None:
    """Only enabled knowledge sources are used for RAG mapping."""
    assert enabled_knowledge_source_ids(make_prepared().settings) == ["alpha"]


def test_build_turn_summary_text_and_function_tool(mocker: MockerFixture) -> None:
    """A text response plus a function tool fills llm_response and tool lists."""
    usage = _patch_usage(mocker)
    response = ModelResponse(
        parts=[
            ToolCallPart(tool_name="calculate", args={"x": 1}, tool_call_id="fn-1"),
            TextPart("hello"),
        ]
    )
    result = ToolReturnPart(
        tool_name="calculate",
        content={"result": 2},
        tool_call_id="fn-1",
    )
    summary = build_turn_summary(
        make_agent_run_outcome(mocker, [response, ModelRequest(parts=[result])]),
        AgentRunDeps(),
        model_id="openai/gpt-test",
        endpoint_path="/v1/query",
        vector_store_ids=[],
        rag_id_mapping={},
    )

    assert summary.llm_response == "hello"
    assert summary.id == "run-1"
    assert summary.token_usage is usage
    assert [call.type for call in summary.tool_calls] == ["function_call"]
    assert [item.type for item in summary.tool_results] == ["function_call_output"]


def test_build_turn_summary_merges_inline_rag_from_deps(mocker: MockerFixture) -> None:
    """Inline auto RAG chunks on deps are merged ahead of tool-mode chunks."""
    _patch_usage(mocker)
    inline_chunk = RAGChunk(content="inline", source="byok", score=0.8)
    inline_doc = ReferencedDocument(doc_title="Inline")
    deps = AgentRunDeps(
        rag_chunks=[inline_chunk],
        referenced_documents=[inline_doc],
    )
    match = KnowledgeMatch(
        content="tool chunk",
        score=0.5,
        metadata={"title": "Tool"},
    )
    call = ToolCallPart(
        tool_name="search_knowledge",
        args={"query": "q"},
        tool_call_id="fs-1",
    )
    result = ToolReturnPart(
        tool_name="search_knowledge",
        content=[match],
        tool_call_id="fs-1",
    )
    summary = build_turn_summary(
        make_agent_run_outcome(
            mocker, [ModelResponse(parts=[call]), ModelRequest(parts=[result])]
        ),
        deps,
        model_id="openai/gpt-test",
        endpoint_path="/v1/query",
        vector_store_ids=["alpha"],
        rag_id_mapping={},
    )

    assert [chunk.content for chunk in summary.rag_chunks] == ["inline", "tool chunk"]
    assert [doc.doc_title for doc in summary.referenced_documents] == [
        "Inline",
        "Tool",
    ]


def test_artifacts_from_byok_match_without_title_or_url() -> None:
    """BYOK FAISS chunks cite via document_id and filename metadata."""
    match = KnowledgeMatch(
        content="great work",
        score=0.9,
        source="2a4d9feb-26d8-4793-0f4c-1eb90fef4416",
        metadata={
            "filename": "greatwork.html",
            "document_id": "file-6cf6caab35924135a43ac71ee8a020f6",
            "knowledge_source": "e2e-test-docs",
        },
    )
    _chunks, documents = artifacts_from_knowledge_matches(
        [match],
        vector_store_ids=["e2e-test-docs"],
        rag_id_mapping={},
    )

    assert len(documents) == 1
    assert documents[0].doc_title == "greatwork.html"
    assert documents[0].document_id == "file-6cf6caab35924135a43ac71ee8a020f6"
    assert documents[0].source == "e2e-test-docs"


def test_build_turn_summary_knowledge_match(mocker: MockerFixture) -> None:
    """search_knowledge returns become file-search calls, chunks, and citations."""
    _patch_usage(mocker)
    match = KnowledgeMatch(
        content="chunk",
        score=0.9,
        source="https://example.com/doc",
        metadata={"title": "Doc"},
    )
    call = ToolCallPart(
        tool_name="search_knowledge",
        args={"query": "q"},
        tool_call_id="fs-1",
    )
    result = ToolReturnPart(
        tool_name="search_knowledge",
        content=[match],
        tool_call_id="fs-1",
    )
    summary = build_turn_summary(
        make_agent_run_outcome(
            mocker, [ModelResponse(parts=[call]), ModelRequest(parts=[result])]
        ),
        AgentRunDeps(),
        model_id="openai/gpt-test",
        endpoint_path="/v1/query",
        vector_store_ids=["alpha"],
        rag_id_mapping={},
    )

    assert [call.name for call in summary.tool_calls] == [DEFAULT_RAG_TOOL]
    assert [item.type for item in summary.tool_results] == ["file_search_call"]
    assert [chunk.content for chunk in summary.rag_chunks] == ["chunk"]
    assert [doc.doc_title for doc in summary.referenced_documents] == ["Doc"]


def test_build_turn_summary_skips_denied_tool_result(mocker: MockerFixture) -> None:
    """Denied tool returns are omitted from the public tool-result list."""
    _patch_usage(mocker)
    call = ToolCallPart(tool_name="fn", args={}, tool_call_id="fn-1")
    result = ToolReturnPart(
        tool_name="fn",
        content="flagged",
        tool_call_id="fn-1",
        outcome="denied",
    )
    summary = build_turn_summary(
        make_agent_run_outcome(
            mocker, [ModelResponse(parts=[call]), ModelRequest(parts=[result])]
        ),
        AgentRunDeps(),
        model_id="openai/gpt-test",
        endpoint_path="/v1/query",
        vector_store_ids=[],
        rag_id_mapping={},
    )

    assert len(summary.tool_calls) == 1
    assert summary.tool_results == []
