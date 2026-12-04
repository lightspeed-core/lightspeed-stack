"""Tests for knowledge-search result mapping."""

from knowledge.types import KnowledgeMatch
from responses.projector.knowledge import (
    file_search_queries,
    file_search_results_from_matches,
    knowledge_matches_from_return,
)


def test_file_search_queries() -> None:
    """Extract search query strings from tool-call argument dicts."""
    assert file_search_queries({"query": "pods"}) == ["pods"]
    assert not file_search_queries({})


def test_knowledge_matches_from_return() -> None:
    """Normalize tool return payloads into knowledge match lists."""
    match = KnowledgeMatch(content="hit", score=1.0)
    assert knowledge_matches_from_return([match]) == [match]
    assert not knowledge_matches_from_return("not a list")


def test_file_search_results_from_matches() -> None:
    """Map knowledge matches to OpenResponses file-search result rows."""
    match = KnowledgeMatch(
        content="Cluster networking.",
        score=0.8,
        id="chunk-1",
        metadata={"title": "Networking"},
    )
    row = file_search_results_from_matches([match])[0]
    assert row.file_id == "chunk-1"
    assert row.text == "Cluster networking."
    assert row.filename == "Networking"
    assert row.score == 0.8
