"""Utilities for building A2A artifact evidence metadata."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from models.common.a2a import A2AEvidence, A2AEvidenceDocument
from models.common.turn_summary import ReferencedDocument

RetrievalMechanism = Literal["rag_tool", "inline_rag", "mcp", "none"]


@dataclass(frozen=True, slots=True)
class A2AEvidenceContext:
    """Configuration needed to accumulate and publish A2A evidence."""

    vector_store_ids: list[str]
    rag_id_mapping: dict[str, str]
    has_rag_tool: bool
    has_mcp_connector: bool
    document_limit: int


def build_a2a_evidence(
    referenced_documents: Sequence[ReferencedDocument],
    output_items: Sequence[Any],
    context: A2AEvidenceContext,
) -> A2AEvidence:
    """Build the evidence envelope for a completed A2A agent run.

    Args:
        referenced_documents: Documents accumulated from RAG and MCP tools.
        output_items: Structured OGX output items captured for the run.
        context: Evidence configuration for the current A2A task.

    Returns:
        A serializable evidence envelope for the final task artifact.

    """
    citation_keys = _citation_keys(output_items)
    documents: list[A2AEvidenceDocument] = []
    seen: set[tuple[str, str]] = set()

    for referenced_document in referenced_documents:
        source = referenced_document.source or "unknown"
        document_id = (
            referenced_document.document_id
            or (
                str(referenced_document.doc_url)
                if referenced_document.doc_url
                else None
            )
            or referenced_document.doc_title
            or ""
        )
        identity = (source, document_id)
        if not document_id or identity in seen:
            continue
        seen.add(identity)

        document_keys = {
            value
            for value in (
                referenced_document.document_id,
                (
                    str(referenced_document.doc_url)
                    if referenced_document.doc_url
                    else None
                ),
                referenced_document.doc_title,
            )
            if value
        }
        documents.append(
            A2AEvidenceDocument(
                source=source,
                document_id=referenced_document.document_id or document_id,
                title=referenced_document.doc_title,
                url=referenced_document.doc_url,
                support="cited" if document_keys & citation_keys else "retrieved",
            )
        )

    documents = documents[: context.document_limit]
    evidence_available = bool(documents)
    retrieval_configured = context.has_rag_tool or context.has_mcp_connector

    if evidence_available:
        status = "available"
        reason = None
    elif retrieval_configured:
        status = "unavailable"
        reason = _unavailable_reason(context)
    else:
        status = "not_configured"
        reason = "No retrieval tools or MCP connectors are configured."

    return A2AEvidence(
        status=status,
        retrieved_by=_retrieved_by(documents, context),
        documents=documents,
        reason=reason,
    )


def _retrieved_by(
    documents: Sequence[A2AEvidenceDocument],
    context: A2AEvidenceContext,
) -> RetrievalMechanism:
    """Select the primary retrieval mechanism for the evidence envelope."""
    if any(document.source.startswith("mcp:") for document in documents):
        return "mcp"
    if documents:
        return "rag_tool"
    if context.has_rag_tool:
        return "rag_tool"
    if context.has_mcp_connector:
        return "mcp"
    return "none"


def _unavailable_reason(context: A2AEvidenceContext) -> str:
    """Describe why configured retrieval produced no documents."""
    if context.has_rag_tool and context.has_mcp_connector:
        return (
            "Configured RAG tools and MCP connectors returned no referenced documents."
        )
    if context.has_mcp_connector:
        return "Configured MCP connectors returned no structured documents."
    return "Configured RAG tools returned no referenced documents."


def _citation_keys(output_items: Sequence[Any]) -> set[str]:
    """Extract URL and file identifiers from OGX output annotations."""
    keys: set[str] = set()
    for item in output_items:
        content = _value(item, "content")
        if isinstance(content, str):
            continue
        for content_part in content or []:
            annotations = _value(content_part, "annotations") or []
            for annotation in annotations:
                annotation_type = _value(annotation, "type")
                if annotation_type == "url_citation":
                    keys.update(
                        value
                        for value in (
                            _value(annotation, "url"),
                            _value(annotation, "title"),
                        )
                        if value
                    )
                elif annotation_type in {
                    "file_citation",
                    "container_file_citation",
                    "file_path",
                }:
                    keys.update(
                        value
                        for value in (
                            _value(annotation, "file_id"),
                            _value(annotation, "filename"),
                        )
                        if value
                    )
    return keys


def _value(value: Any, key: str) -> Any:
    """Read a field from a mapping or object without changing its value."""
    if isinstance(value, Mapping):
        return value.get(key)
    return getattr(value, key, None)
