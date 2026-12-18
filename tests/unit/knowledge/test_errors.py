"""Unit tests for knowledge registry errors."""

from knowledge.errors import (
    DuplicateKnowledgeSourceError,
    KnowledgeError,
    KnowledgeSourceNotDynamicError,
    KnowledgeSourceNotFoundError,
)


def test_knowledge_source_not_found_inherits_knowledge_error() -> None:
    """Request-time not-found errors are mapped at the HTTP boundary."""
    assert issubclass(KnowledgeSourceNotFoundError, KnowledgeError)


def test_knowledge_source_not_dynamic_inherits_knowledge_error() -> None:
    """Runtime mutation of a static source is a knowledge error."""
    error = KnowledgeSourceNotDynamicError("docs-rag")
    assert isinstance(error, KnowledgeError)
    assert error.name == "docs-rag"
    assert "docs-rag" in str(error)


def test_duplicate_source_error_is_not_a_knowledge_error() -> None:
    """Startup registration collisions stay outside HTTP-mapped errors."""
    assert not issubclass(DuplicateKnowledgeSourceError, KnowledgeError)
