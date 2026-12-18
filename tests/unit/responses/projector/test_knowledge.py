"""Tests for knowledge-search result mapping."""

from knowledge.types import KnowledgeChunk, KnowledgeDocument, KnowledgeMatch
from responses.models.items import FileSearchToolCallResult
from responses.projector.knowledge import (
    file_search_queries,
    file_search_results_from_matches,
    knowledge_matches_from_return,
)
from responses.prompt.knowledge import knowledge_matches_from_file_search_results


def test_file_search_queries() -> None:
    """Extract search query strings from tool-call argument dicts."""
    assert file_search_queries({"query": "pods"}) == ["pods"]
    assert not file_search_queries({})


def test_knowledge_matches_from_return() -> None:
    """Normalize tool return payloads into knowledge match lists."""
    match = KnowledgeMatch(
        chunk=KnowledgeChunk(content="hit", id="hit"),
        document=KnowledgeDocument(id="hit"),
        score=1.0,
    )
    assert knowledge_matches_from_return([match]) == [match]
    assert not knowledge_matches_from_return("not a list")


def test_file_search_results_from_matches() -> None:
    """Map knowledge matches to OpenResponses file-search result rows."""
    match = KnowledgeMatch(
        chunk=KnowledgeChunk(
            content="Cluster networking.",
            id="chunk-1",
            metadata={"title": "Networking"},
        ),
        document=KnowledgeDocument(id="chunk-1"),
        score=0.8,
        id="chunk-1",
    )
    row = file_search_results_from_matches([match])[0]
    assert row.file_id == "chunk-1"
    assert row.text == "Cluster networking."
    assert row.filename == "Networking"
    assert row.score == 0.8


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


def test_file_search_results_round_trip() -> None:
    """Result rows survive a match conversion in both directions."""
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
