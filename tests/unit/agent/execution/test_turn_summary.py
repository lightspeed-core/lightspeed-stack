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
    build_turn_summary,
    enabled_knowledge_source_ids,
)
from constants import DEFAULT_RAG_TOOL
from knowledge.types import KnowledgeChunk, KnowledgeDocument, KnowledgeMatch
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


def test_build_turn_summary_knowledge_match(mocker: MockerFixture) -> None:
    """search_knowledge returns become file-search calls.

    RAG chunks and citations are the ones recorded on the run. The tool
    return is not parsed into a second copy of those chunks.
    """
    _patch_usage(mocker)
    match = KnowledgeMatch(
        chunk=KnowledgeChunk(content="chunk", id="chunk-1"),
        document=KnowledgeDocument(id="doc-1", title="Doc"),
        score=0.9,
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
        AgentRunDeps(
            rag_chunks=[RAGChunk(content="chunk", source="docs", score=0.9)],
            referenced_documents=[ReferencedDocument(doc_title="Doc")],
        ),
        model_id="openai/gpt-test",
        endpoint_path="/v1/query",
        vector_store_ids=["alpha"],
        rag_id_mapping={},
    )

    assert [call.name for call in summary.tool_calls] == [DEFAULT_RAG_TOOL]
    assert [item.type for item in summary.tool_results] == ["file_search_call"]
    assert [chunk.content for chunk in summary.rag_chunks] == ["chunk"]
    assert summary.rag_chunks[0].source == "docs"
    assert [doc.doc_title for doc in summary.referenced_documents] == ["Doc"]


def test_build_turn_summary_copies_auto_rag_chunks(mocker: MockerFixture) -> None:
    """Auto-mode chunks recorded on the run are copied with no tool return."""
    _patch_usage(mocker)
    summary = build_turn_summary(
        make_agent_run_outcome(mocker, [ModelResponse(parts=[TextPart("hello")])]),
        AgentRunDeps(
            rag_chunks=[RAGChunk(content="auto chunk", source="docs", score=0.4)]
        ),
        model_id="openai/gpt-test",
        endpoint_path="/v1/query",
        vector_store_ids=["alpha"],
        rag_id_mapping={},
    )

    assert [chunk.content for chunk in summary.rag_chunks] == ["auto chunk"]
    assert summary.rag_chunks[0].source == "docs"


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
