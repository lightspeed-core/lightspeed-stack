"""Map OpenResponses file search results into agent knowledge tool returns."""

from collections.abc import Sequence
import uuid

from knowledge.types import KnowledgeChunk, KnowledgeDocument, KnowledgeMatch
from responses.models.items import FileSearchToolCallResult


def knowledge_matches_from_file_search_results(
    results: Sequence[FileSearchToolCallResult],
) -> list[KnowledgeMatch]:
    """Rebuild knowledge matches from OpenResponses file_search_call results.

    Filename is stored as metadata title when the attributes map does not
    already carry that key, matching file_search_results_from_matches in the
    projector knowledge module.

    Args:
        results: Result rows from a file_search_call input item.

    Returns:
        Knowledge matches for a search_knowledge tool return.

    """
    matches: list[KnowledgeMatch] = []
    for result in results:
        metadata = dict(result.attributes or {})
        if result.filename and "title" not in metadata:
            metadata["title"] = result.filename
        content = result.text or ""
        score = result.score if result.score is not None else 0.0
        matches.append(
            KnowledgeMatch(
                chunk=KnowledgeChunk(
                    content=content,
                    id=result.file_id or str(uuid.uuid4()),
                    metadata=metadata,
                ),
                document=KnowledgeDocument(
                    id=result.file_id or str(uuid.uuid4()),
                    title=result.filename,
                    metadata=metadata,
                ),
                score=score,
                id=result.file_id or str(uuid.uuid4()),
            )
        )
    return matches
