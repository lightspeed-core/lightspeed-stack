"""Citations and RAG chunks recorded from knowledge matches onto an agent run."""

from typing import Optional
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
    absolute URI. Matches without content, or without a title or URL, are
    skipped. Documents already on the run are kept. Duplicate URL and title
    pairs are removed.

    Parameters:
        deps: Per-run collector updated by knowledge search.
        matches: Ranked matches from auto-mode injection or the search tool.

    """
    documents: list[ReferencedDocument] = []
    for match in matches:
        if not match.content:
            continue
        metadata = match.metadata
        raw_title = metadata.get("title")
        title = raw_title if isinstance(raw_title, str) and raw_title else None
        doc_url = _citation_url(match.source)
        if title is None and doc_url is None:
            continue

        raw_source = metadata.get("knowledge_source")
        raw_document_id = metadata.get("document_id")
        if not isinstance(raw_document_id, str) or not raw_document_id:
            raw_document_id = metadata.get("doc_id")
        documents.append(
            ReferencedDocument(
                doc_title=title,
                doc_url=doc_url,
                source=(
                    raw_source if isinstance(raw_source, str) and raw_source else None
                ),
                document_id=(
                    raw_document_id
                    if isinstance(raw_document_id, str) and raw_document_id
                    else None
                ),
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
