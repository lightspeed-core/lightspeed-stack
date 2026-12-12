"""Unit tests for A2A artifact evidence construction."""

from typing import Any

from pydantic import AnyUrl
from pydantic_ai.messages import NativeToolReturnPart

from models.common.turn_summary import ReferencedDocument
from utils.a2a_evidence import A2AEvidenceContext, build_a2a_evidence
from utils.agents.tool_processor import referenced_documents_from_mcp_result


def _context(
    *,
    document_limit: int = 10,
    has_rag_tool: bool = True,
    has_mcp_connector: bool = False,
) -> A2AEvidenceContext:
    """Build an evidence context for tests."""
    return A2AEvidenceContext(
        vector_store_ids=["vs-1"],
        rag_id_mapping={},
        has_rag_tool=has_rag_tool,
        has_mcp_connector=has_mcp_connector,
        document_limit=document_limit,
    )


def _document(
    document_id: str = "doc-1",
    *,
    source: str | None = "knowledge",
    title: str | None = "Doc",
    url: str | None = "https://example.com/doc",
) -> ReferencedDocument:
    """Build a referenced document for tests."""
    return ReferencedDocument(
        document_id=document_id,
        source=source,
        doc_title=title,
        doc_url=AnyUrl(url) if url else None,
    )


def test_build_a2a_evidence_deduplicates_and_caps_documents() -> None:
    """Evidence deduplicates repeated documents and applies the configured cap."""
    documents = [
        _document("doc-1"),
        _document("doc-1", source="knowledge"),
        _document("doc-2"),
        _document("doc-3"),
    ]

    evidence = build_a2a_evidence(documents, [], _context(document_limit=2))

    assert evidence.status == "available"
    assert evidence.retrieved_by == "rag_tool"
    assert [document.document_id for document in evidence.documents] == [
        "doc-1",
        "doc-2",
    ]


def test_build_a2a_evidence_reports_unavailable_and_not_configured() -> None:
    """Configured and unconfigured retrieval paths report their status and reason."""
    unavailable = build_a2a_evidence(
        [], [], _context(has_rag_tool=True, has_mcp_connector=True)
    )
    not_configured = build_a2a_evidence(
        [], [], _context(has_rag_tool=False, has_mcp_connector=False)
    )

    assert unavailable.status == "unavailable"
    assert unavailable.retrieved_by == "rag_tool"
    assert unavailable.reason == (
        "Configured RAG tools and MCP connectors returned no referenced documents."
    )
    assert not_configured.status == "not_configured"
    assert not_configured.retrieved_by == "none"
    assert not_configured.reason == (
        "No retrieval tools or MCP connectors are configured."
    )


def test_rag_and_mcp_use_the_same_fixed_evidence_envelope() -> None:
    """RAG and MCP evidence are exposed through the same response schema."""
    rag_evidence = build_a2a_evidence([_document()], [], _context())
    mcp_evidence = build_a2a_evidence(
        [_document(source="mcp:docs")],
        [],
        _context(has_rag_tool=False, has_mcp_connector=True),
    )

    expected_fields = {
        "schema_version",
        "status",
        "retrieved_by",
        "documents",
        "reason",
    }
    assert rag_evidence.model_dump().keys() == expected_fields
    assert mcp_evidence.model_dump().keys() == expected_fields
    assert rag_evidence.schema_version == mcp_evidence.schema_version == 1
    assert rag_evidence.status == mcp_evidence.status == "available"


def test_build_a2a_evidence_marks_annotation_matches_as_cited() -> None:
    """Output annotations promote matching documents from retrieved to cited."""
    output_items: list[dict[str, Any]] = [
        {
            "content": [
                {
                    "annotations": [
                        {
                            "type": "url_citation",
                            "url": "https://example.com/doc",
                        }
                    ]
                }
            ]
        }
    ]

    evidence = build_a2a_evidence([_document()], output_items, _context())

    assert evidence.status == "available"
    assert evidence.documents[0].support == "cited"


def test_build_a2a_evidence_does_not_cite_same_title_documents() -> None:
    """A citation for one document does not mark another same-title document."""
    documents = [
        _document("doc-1", title="Overview", url="https://example.com/one"),
        _document("doc-2", title="Overview", url="https://example.com/two"),
    ]
    output_items: list[dict[str, Any]] = [
        {
            "content": [
                {
                    "annotations": [
                        {
                            "type": "url_citation",
                            "url": "https://example.com/one",
                            "title": "Overview",
                        }
                    ]
                }
            ]
        }
    ]

    evidence = build_a2a_evidence(documents, output_items, _context())

    assert [document.support for document in evidence.documents] == [
        "cited",
        "retrieved",
    ]


def test_build_a2a_evidence_uses_unambiguous_title_fallback() -> None:
    """A unique title can cite a document without a stable identifier or URL."""
    documents = [_document("", title="Overview", url=None)]
    output_items: list[dict[str, Any]] = [
        {
            "content": [
                {
                    "annotations": [
                        {
                            "type": "url_citation",
                            "title": "Overview",
                        }
                    ]
                }
            ]
        }
    ]

    evidence = build_a2a_evidence(documents, output_items, _context())

    assert evidence.documents[0].support == "cited"


def test_build_a2a_evidence_counts_repeated_title_document_once() -> None:
    """Repeated retrievals of one title-only document do not block title fallback."""
    documents = [_document("", title="Overview", url=None)] * 2
    output_items: list[dict[str, Any]] = [
        {
            "content": [
                {
                    "annotations": [
                        {
                            "type": "url_citation",
                            "title": "Overview",
                        }
                    ]
                }
            ]
        }
    ]

    evidence = build_a2a_evidence(documents, output_items, _context())

    assert evidence.documents[0].support == "cited"


def test_build_a2a_evidence_matches_urls_with_trailing_slash() -> None:
    """Equivalent URLs with different trailing slashes are treated as the same key."""
    documents = [_document("doc-1", title="Overview", url="https://example.com/doc")]
    output_items: list[dict[str, Any]] = [
        {
            "content": [
                {
                    "annotations": [
                        {
                            "type": "url_citation",
                            "url": "https://example.com/doc/",
                            "title": "Overview",
                        }
                    ]
                }
            ]
        }
    ]

    evidence = build_a2a_evidence(documents, output_items, _context())

    assert evidence.documents[0].support == "cited"


def test_structured_mcp_result_becomes_referenced_documents() -> None:
    """Structured MCP documents are converted to referenced documents."""
    part = NativeToolReturnPart(
        tool_name="mcp_server:docs",
        tool_call_id="mcp-call-1",
        content={
            "output": {
                "documents": [
                    {
                        "source": "mcp:docs",
                        "document_id": "doc-1",
                        "title": "Doc",
                        "url": "https://example.com/doc",
                    }
                ]
            }
        },
    )

    documents = referenced_documents_from_mcp_result(part)
    evidence = build_a2a_evidence(
        documents, [], _context(has_rag_tool=False, has_mcp_connector=True)
    )

    assert evidence.status == "available"
    assert evidence.retrieved_by == "mcp"
    assert evidence.documents[0].source == "mcp:docs"
    assert evidence.documents[0].document_id == "doc-1"
    assert evidence.documents[0].title == "Doc"
    assert evidence.documents[0].url == AnyUrl("https://example.com/doc")


def test_mcp_document_origin_is_normalized_for_retrieval_classification() -> None:
    """MCP documents remain MCP evidence even if the connector labels its source."""
    part = NativeToolReturnPart(
        tool_name="mcp_server:redhatdocs",
        tool_call_id="mcp-call-1",
        content={
            "output": {
                "documents": [
                    {
                        "source": "knowledge",
                        "document_id": "doc-1",
                        "title": "Doc",
                        "url": "https://example.com/doc",
                    }
                ]
            }
        },
    )

    documents = referenced_documents_from_mcp_result(part)
    evidence = build_a2a_evidence(
        documents, [], _context(has_rag_tool=False, has_mcp_connector=True)
    )

    assert evidence.retrieved_by == "mcp"
    assert evidence.documents[0].source == "mcp:redhatdocs"


def test_solr_style_mcp_result_becomes_referenced_documents() -> None:
    """LCS Solr-style MCP output is converted to referenced documents."""
    part = NativeToolReturnPart(
        tool_name="mcp_server:redhatdocs",
        tool_call_id="mcp-call-2",
        content={
            "output": {
                "response": {
                    "docs": [
                        {
                            "id": "solr-1",
                            "title": "Kubernetes route",
                            "online_source_url": "https://example.com/route",
                        }
                    ]
                }
            }
        },
    )

    documents = referenced_documents_from_mcp_result(part)
    evidence = build_a2a_evidence(
        documents, [], _context(has_rag_tool=False, has_mcp_connector=True)
    )

    assert evidence.status == "available"
    assert evidence.retrieved_by == "mcp"
    assert evidence.documents[0].source == "mcp:redhatdocs"
    assert evidence.documents[0].document_id == "solr-1"
    assert evidence.documents[0].title == "Kubernetes route"
    assert evidence.documents[0].url == AnyUrl("https://example.com/route")
    assert evidence.documents[0].support == "retrieved"


def test_red_hat_docs_mcp_result_becomes_referenced_documents() -> None:
    """Red Hat docs MCP searches are converted to referenced documents."""
    part = NativeToolReturnPart(
        tool_name="mcp_server:docs-mcp",
        tool_call_id="mcp-call-3",
        content={
            "output": {
                "result": {
                    "results": [
                        {
                            "allTitle": "Expose and route workloads on Kubernetes",
                            "url": "https://docs.redhat.com/example",
                        }
                    ]
                }
            }
        },
    )

    documents = referenced_documents_from_mcp_result(part)
    evidence = build_a2a_evidence(
        documents, [], _context(has_rag_tool=False, has_mcp_connector=True)
    )

    assert evidence.status == "available"
    assert evidence.retrieved_by == "mcp"
    assert evidence.documents[0].source == "mcp:docs-mcp"
    assert evidence.documents[0].document_id == "https://docs.redhat.com/example"
    assert evidence.documents[0].title == "Expose and route workloads on Kubernetes"
    assert evidence.documents[0].url == AnyUrl("https://docs.redhat.com/example")
    assert evidence.documents[0].support == "retrieved"


def test_plain_mcp_text_is_not_treated_as_document_evidence() -> None:
    """Plain MCP text output does not create evidence documents."""
    part = NativeToolReturnPart(
        tool_name="mcp:docs",
        tool_call_id="mcp-call-1",
        content={"output": "See https://example.com"},
    )

    assert not referenced_documents_from_mcp_result(part)


def test_structured_non_search_mcp_result_is_not_treated_as_document_evidence() -> None:
    """Structured non-search MCP output does not create evidence documents."""
    part = NativeToolReturnPart(
        tool_name="mcp_server:calculator",
        tool_call_id="mcp-call-4",
        content={"output": {"answer": 42}},
    )

    documents = referenced_documents_from_mcp_result(part)
    evidence = build_a2a_evidence(
        documents, [], _context(has_rag_tool=False, has_mcp_connector=True)
    )

    assert evidence.status == "unavailable"
    assert evidence.retrieved_by == "mcp"
    assert evidence.documents == []
    assert evidence.reason == (
        "Configured MCP connectors returned no structured documents."
    )


def test_unsupported_structured_mcp_search_schema_is_ignored() -> None:
    """Unrecognized search output does not create evidence documents."""
    part = NativeToolReturnPart(
        tool_name="mcp_server:search",
        tool_call_id="mcp-call-5",
        content={
            "output": {
                "hits": [
                    {
                        "heading": "Unsupported result",
                        "address": "https://example.com/unsupported",
                    }
                ]
            }
        },
    )

    documents = referenced_documents_from_mcp_result(part)
    evidence = build_a2a_evidence(
        documents, [], _context(has_rag_tool=False, has_mcp_connector=True)
    )

    assert evidence.status == "unavailable"
    assert evidence.retrieved_by == "mcp"
    assert evidence.documents == []


def test_bare_results_mcp_schema_is_ignored() -> None:
    """A bare results collection does not use one of the supported document shapes."""
    part = NativeToolReturnPart(
        tool_name="mcp_server:docs",
        tool_call_id="mcp-call-6",
        content={
            "output": {
                "results": [
                    {
                        "title": "Bare result",
                        "url": "https://example.com/bare-result",
                    }
                ]
            }
        },
    )

    documents = referenced_documents_from_mcp_result(part)
    evidence = build_a2a_evidence(
        documents, [], _context(has_rag_tool=False, has_mcp_connector=True)
    )

    assert evidence.status == "unavailable"
    assert evidence.documents == []
