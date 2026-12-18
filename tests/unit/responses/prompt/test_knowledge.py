"""Tests for file search result to knowledge match mapping (prompt direction)."""

from knowledge.types import KnowledgeChunk, KnowledgeDocument, KnowledgeMatch
from responses.models.items import FileSearchToolCallResult
from responses.projector.knowledge import file_search_results_from_matches
from responses.prompt.knowledge import knowledge_matches_from_file_search_results


def test_knowledge_matches_from_file_search_results() -> None:
    """Rebuild knowledge matches from OpenResponses result rows."""
    row = FileSearchToolCallResult(
        file_id="chunk-1",
        filename="Networking",
        text="Cluster networking.",
        score=0.8,
        attributes={"source": "docs"},
    )
    match = knowledge_matches_from_file_search_results([row])[0]
    assert match.id == "chunk-1"
    assert match.content == "Cluster networking."
    assert match.score == 0.8
    assert match.metadata["title"] == "Networking"
    assert match.metadata["source"] == "docs"


def test_knowledge_matches_from_file_search_results_without_file_id() -> None:
    """A result with no file_id still becomes a match with a generated id."""
    row = FileSearchToolCallResult(text="hit", score=0.1)
    match = knowledge_matches_from_file_search_results([row])[0]
    assert match.content == "hit"
    assert match.score == 0.1
    assert match.id


def test_file_search_results_round_trip_with_projector() -> None:
    """Projector rows and prompt restore stay consistent in both directions."""
    original = KnowledgeMatch(
        chunk=KnowledgeChunk(
            content="hit",
            id="id-1",
            metadata={"title": "Doc", "extra": "kept"},
        ),
        document=KnowledgeDocument(id="id-1"),
        score=0.5,
        id="id-1",
    )
    rows = file_search_results_from_matches([original])
    restored = knowledge_matches_from_file_search_results(rows)[0]
    assert restored.id == original.id
    assert restored.content == original.content
    assert restored.score == original.score
    assert restored.metadata["title"] == "Doc"
    assert restored.metadata["extra"] == "kept"
