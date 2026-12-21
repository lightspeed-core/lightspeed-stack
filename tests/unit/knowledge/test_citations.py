"""Tests for recording knowledge matches on agent run deps."""

from knowledge.citations import record_referenced_documents
from knowledge.types import KnowledgeMatch
from models.common.agents.run_deps import AgentRunDeps


def test_record_referenced_documents_byok_filename_and_document_id() -> None:
    """BYOK FAISS chunks cite via filename and document_id without a URL."""
    deps = AgentRunDeps()
    match = KnowledgeMatch(
        content="great work",
        score=0.9,
        source="2a4d9feb-26d8-4793-0f4c-1eb90fef4416",
        metadata={
            "filename": "greatwork.html",
            "document_id": "file-6cf6caab35924135a43ac71ee8a020f6",
            "knowledge_source": "e2e-test-docs",
        },
    )

    record_referenced_documents(deps, [match])

    assert len(deps.referenced_documents) == 1
    doc = deps.referenced_documents[0]
    assert doc.doc_title == "greatwork.html"
    assert doc.document_id == "file-6cf6caab35924135a43ac71ee8a020f6"
    assert doc.source == "e2e-test-docs"
    assert doc.doc_url is None
