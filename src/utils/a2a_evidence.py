"""Utilities for building A2A artifact evidence metadata."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from models.common.a2a import A2AEvidence, A2AEvidenceDocument
from models.common.turn_summary import ReferencedDocument

RetrievalMechanism = Literal["rag_tool", "inline_rag", "mcp", "none"]


@dataclass(frozen=True, slots=True)
class CitationKeys:
    """Citation identities extracted from output annotations."""

    stable: set[str]
    fallback: set[str]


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
    title_counts = _title_counts(referenced_documents)

    for referenced_document in referenced_documents:
        identity = _document_identity(referenced_document)
        source, document_id = identity
        if not document_id or identity in seen:
            continue
        seen.add(identity)

        documents.append(
            A2AEvidenceDocument(
                source=source,
                document_id=referenced_document.document_id or document_id,
                title=referenced_document.doc_title,
                url=referenced_document.doc_url,
                support=_document_support(
                    referenced_document, citation_keys, title_counts
                ),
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


def _document_support(
    referenced_document: ReferencedDocument,
    citation_keys: CitationKeys,
    title_counts: Counter[str],
) -> Literal["cited", "retrieved"]:
    """Classify whether a retrieved document is also cited by output annotations."""
    document_url = (
        _normalize_url(referenced_document.doc_url)
        if referenced_document.doc_url
        else None
    )
    stable_keys = {
        value
        for value in (
            referenced_document.document_id,
            document_url,
        )
        if value
    }
    fallback_title = referenced_document.doc_title or ""
    if stable_keys & citation_keys.stable:
        return "cited"
    if (
        not stable_keys
        and fallback_title
        and title_counts[fallback_title] == 1
        and fallback_title in citation_keys.fallback
    ):
        return "cited"
    return "retrieved"


def _title_counts(referenced_documents: Sequence[ReferencedDocument]) -> Counter[str]:
    """Count each title once per distinct document identity."""
    title_counts: Counter[str] = Counter()
    title_identities: set[tuple[str, str]] = set()
    for document in referenced_documents:
        if not document.doc_title:
            continue
        identity = _document_identity(document)
        if identity in title_identities:
            continue
        title_identities.add(identity)
        title_counts[document.doc_title] += 1
    return title_counts


def _document_identity(referenced_document: ReferencedDocument) -> tuple[str, str]:
    """Return the source and stable identifier used to distinguish documents."""
    source = referenced_document.source or "unknown"
    document_id = (
        referenced_document.document_id
        or (
            _normalize_url(referenced_document.doc_url)
            if referenced_document.doc_url
            else None
        )
        or referenced_document.doc_title
        or ""
    )
    return source, document_id


def _normalize_url(value: object) -> str:
    """Normalize a URL for identity comparison while preserving file identifiers."""
    return str(value).rstrip("/")


def _unavailable_reason(context: A2AEvidenceContext) -> str:
    """Describe why configured retrieval produced no documents."""
    if context.has_rag_tool and context.has_mcp_connector:
        return (
            "Configured RAG tools and MCP connectors returned no referenced documents."
        )
    if context.has_mcp_connector:
        return "Configured MCP connectors returned no structured documents."
    return "Configured RAG tools returned no referenced documents."


def _citation_keys(output_items: Sequence[Any]) -> CitationKeys:
    """Extract stable and fallback citation identities from output annotations."""
    stable_keys: set[str] = set()
    fallback_keys: set[str] = set()
    for item in output_items:
        content = _value(item, "content")
        if isinstance(content, str):
            continue
        for content_part in content or []:
            annotations = _value(content_part, "annotations") or []
            for annotation in annotations:
                annotation_type = _value(annotation, "type")
                if annotation_type == "url_citation":
                    stable_keys.update(
                        _normalize_url(value)
                        for value in (_value(annotation, "url"),)
                        if value
                    )
                    if title := _value(annotation, "title"):
                        fallback_keys.add(str(title))
                elif annotation_type in {
                    "file_citation",
                    "container_file_citation",
                    "file_path",
                }:
                    stable_keys.update(
                        str(value)
                        for value in (_value(annotation, "file_id"),)
                        if value
                    )
                    fallback_keys.update(
                        str(value)
                        for value in (_value(annotation, "filename"),)
                        if value
                    )
    return CitationKeys(stable=stable_keys, fallback=fallback_keys)


def _value(value: Any, key: str) -> Any:
    """Read a field from a mapping or object without changing its value."""
    if isinstance(value, Mapping):
        return value.get(key)
    return getattr(value, key, None)
