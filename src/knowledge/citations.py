"""Citations and RAG chunks recorded from knowledge matches onto an agent run."""

from pydantic import AnyUrl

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
        documents.append(
            ReferencedDocument(
                doc_title=match.document.title,
                doc_url=AnyUrl(match.document.url) if match.document.url else None,
                source=match.source,
                document_id=match.document.id,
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
        chunks.append(
            RAGChunk(
                content=match.chunk.content,
                source=match.source,
                score=match.score,
                attributes=dict(match.metadata) or None,
            )
        )

    deps.rag_chunks = [*deps.rag_chunks, *chunks]
