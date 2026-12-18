"""Unit tests for knowledge errors."""

from knowledge.errors import (
    DuplicateKnowledgeSourceError,
    KnowledgeError,
    KnowledgeSourceNotDynamicError,
    KnowledgeSourceNotFoundError,
    VectorStoreReadOnlyError,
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


def test_vector_store_read_only_error_inherits_knowledge_error() -> None:
    """A write against a read-only store is a knowledge error."""
    error = VectorStoreReadOnlyError("FaissVectorStore")
    assert isinstance(error, KnowledgeError)
    assert error.store == "FaissVectorStore"
    assert str(error) == "FaissVectorStore does not accept document writes"


def test_duplicate_source_error_inherits_knowledge_error() -> None:
    """A repeated source name is a knowledge error."""
    error = DuplicateKnowledgeSourceError("docs-rag")
    assert isinstance(error, KnowledgeError)
    assert error.name == "docs-rag"
    assert "docs-rag" in str(error)
