"""Citations and RAG chunks recorded from knowledge matches onto an agent run."""

from collections.abc import Mapping
from typing import Any, Optional
from urllib.parse import urlparse

from pydantic import AnyUrl, ValidationError

from knowledge.types import KnowledgeMatch
from models.common.agents.run_deps import AgentRunDeps
from models.common.turn_summary import RAGChunk, ReferencedDocument
from utils.referenced_documents import deduplicate_referenced_documents


def record_referenced_documents(
    deps: AgentRunDeps, matches: list[KnowledgeMatch]
) -> None:
    """Append citable matches to the run's referenced documents.

    The citation URL is ``KnowledgeMatch.source`` when that value is an
    absolute URI, or a URL from common metadata keys. Matches without
    content are skipped. BYOK chunks often have ``filename`` and
    ``document_id`` but no HTTP URL; those still produce a citation.
    ``document_id`` fills in ``doc_title`` when title and filename are absent.
    Matches with no title and no URL are skipped.
    Documents already on the run are kept. Duplicate URL and title pairs
    are removed.

    Parameters:
        deps: Per-run collector updated by knowledge search.
        matches: Ranked matches from auto-mode injection or the search tool.

    """
    documents: list[ReferencedDocument] = []
    for match in matches:
        if not match.content:
            continue
        metadata = match.metadata
        title = _metadata_str(metadata, "title") or _metadata_str(metadata, "filename")
        doc_url = _citation_url(match.source) or _citation_url_from_metadata(metadata)
        document_id = _metadata_str(metadata, "document_id") or _metadata_str(
            metadata, "doc_id"
        )
        title = title or document_id
        if title is None and doc_url is None:
            continue

        raw_source = metadata.get("knowledge_source")
        documents.append(
            ReferencedDocument(
                doc_title=title,
                doc_url=doc_url,
                source=(
                    raw_source if isinstance(raw_source, str) and raw_source else None
                ),
                document_id=document_id,
            )
        )

    deps.referenced_documents = deduplicate_referenced_documents(
        [*deps.referenced_documents, *documents]
    )


def record_rag_chunks(deps: AgentRunDeps, matches: list[KnowledgeMatch]) -> None:
    """Append knowledge matches to the run's RAG chunks.

    Matches without content are skipped. Chunks already on the run are kept.
    The chunk source is ``metadata['knowledge_source']`` when that value is a
    non-empty string. Match metadata is stored on the chunk attributes.

    Parameters:
        deps: Per-run collector updated by knowledge search.
        matches: Ranked matches from auto-mode injection or the search tool.

    """
    chunks: list[RAGChunk] = []
    for match in matches:
        if not match.content:
            continue
        metadata = match.metadata
        raw_source = metadata.get("knowledge_source")
        chunks.append(
            RAGChunk(
                content=match.content,
                source=(
                    raw_source if isinstance(raw_source, str) and raw_source else None
                ),
                score=match.score,
                attributes=dict(metadata) or None,
            )
        )

    deps.rag_chunks = [*deps.rag_chunks, *chunks]


_METADATA_URL_KEYS: tuple[str, ...] = (
    "reference_url",
    "doc_url",
    "docs_url",
    "url",
    "link",
)


def _metadata_str(metadata: Mapping[str, Any], key: str) -> Optional[str]:
    """Return a non-empty string metadata value."""
    value = metadata.get(key)
    return value if isinstance(value, str) and value else None


def _citation_url_from_metadata(metadata: Mapping[str, Any]) -> Optional[AnyUrl]:
    """Return the first absolute URI found in match metadata."""
    for key in _METADATA_URL_KEYS:
        if parsed := _citation_url(_metadata_str(metadata, key)):
            return parsed
    return None


def _citation_url(value: Optional[str]) -> Optional[AnyUrl]:
    """Return ``value`` when it is an absolute URI.

    Parameters:
        value: Candidate citation URL from ``KnowledgeMatch.source``.

    Returns:
        Parsed URI, or ``None`` when the value is missing or not a URL.

    """
    if not value:
        return None
    parsed = urlparse(value)
    if not parsed.scheme or not parsed.netloc:
        return None
    try:
        return AnyUrl(value)
    except ValidationError:
        return None
