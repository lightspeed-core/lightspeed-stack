"""Unit tests for knowledge document chunking and embedding."""

from typing import Any

import pytest

from knowledge.processing.chunking import chunk_document
from knowledge.processing.embedding import embed_chunk, embed_chunks
from knowledge.types import KnowledgeChunk, KnowledgeDocument


class _Conversion:  # pylint: disable=too-few-public-methods
    """Stand-in for a Docling conversion result."""

    def __init__(self, document: str) -> None:
        """Store the converted document object the chunker will see."""
        self.document = document


class _FakeConverter:  # pylint: disable=too-few-public-methods
    """Records Markdown conversion without loading Docling models."""

    def __init__(self) -> None:
        """Start with no recorded conversion."""
        self.calls: list[tuple[str, str]] = []

    def convert_string(
        self,
        content: str,
        *,
        format: Any,  # pylint: disable=redefined-builtin
        name: str,
    ) -> _Conversion:
        """Record the Markdown input and return a fixed document."""
        self.calls.append((content, name))
        assert format is not None
        return _Conversion("converted")


class _FakeChunker:
    """Returns contextualized text for two synthetic chunks."""

    def chunk(self, *, dl_doc: Any) -> list[str]:
        """Yield one raw chunk per section of the converted document."""
        assert dl_doc == "converted"
        return ["one", "two"]

    def contextualize(self, chunk: str) -> str:
        """Prefix a chunk the way Docling's contextualize does."""
        return f"context: {chunk}"


class _FakeEmbedder:  # pylint: disable=too-few-public-methods
    """Returns one vector per document and records the call."""

    def __init__(self) -> None:
        """Start with no recorded embedding calls."""
        self.documents: list[str | list[str]] = []

    async def embed_documents(
        self,
        documents: str | list[str],
        *,
        settings: dict[str, int] | None = None,
    ) -> Any:
        """Record documents and return a vector per input string."""
        assert settings == {"dimensions": 3}
        self.documents.append(documents)
        texts = [documents] if isinstance(documents, str) else documents

        class _Result:  # pylint: disable=too-few-public-methods
            embeddings = [[float(index), 0.5] for index, _text in enumerate(texts)]

        return _Result()


def test_knowledge_document_carries_source_and_metadata() -> None:
    """A document cites an optional source and keeps its own metadata."""
    document = KnowledgeDocument(
        content="body",
        source="notes.md",
        id="file-1",
        metadata={"kind": "upload"},
    )
    assert document.source == "notes.md"
    assert document.metadata == {"kind": "upload"}

    first = KnowledgeDocument(content="one")
    second = KnowledgeDocument(content="two")
    assert first.source is None
    assert first.metadata == {}
    assert first.metadata is not second.metadata


def test_blank_document_returns_no_chunks() -> None:
    """Whitespace-only content does not call the converter."""
    converter = _FakeConverter()
    chunks = chunk_document(
        KnowledgeDocument(content="  \n", source="notes.md", id="file-1"),
        converter=converter,  # type: ignore[arg-type]
        chunker=_FakeChunker(),  # type: ignore[arg-type]
    )
    assert not chunks
    assert not converter.calls


def test_chunk_document_uses_contextualized_markdown() -> None:
    """Chunk text is contextualized and keeps the document source and metadata."""
    converter = _FakeConverter()
    chunks = chunk_document(
        KnowledgeDocument(
            content="# Title\n\nBody",
            source="notes.md",
            id="file-1",
            metadata={"kind": "upload"},
        ),
        converter=converter,  # type: ignore[arg-type]
        chunker=_FakeChunker(),  # type: ignore[arg-type]
    )
    assert converter.calls == [("# Title\n\nBody", "file-1")]
    assert [chunk.content for chunk in chunks] == ["context: one", "context: two"]
    assert [chunk.source for chunk in chunks] == ["notes.md", "notes.md"]
    assert [chunk.metadata for chunk in chunks] == [
        {
            "document_id": "file-1",
            "document_metadata": {"kind": "upload"},
        },
        {
            "document_id": "file-1",
            "document_metadata": {"kind": "upload"},
        },
    ]
    assert chunks[0].id != chunks[1].id


@pytest.mark.asyncio
async def test_embed_chunk_uses_embed_documents() -> None:
    """A single chunk is embedded as a document, not a query."""
    embedder = _FakeEmbedder()
    chunk = KnowledgeChunk(content="context: one", id="chunk-1", source="notes.md")
    vector = await embed_chunk(
        chunk,
        embedder,  # type: ignore[arg-type]
        settings={"dimensions": 3},
    )
    assert embedder.documents == ["context: one"]
    assert list(vector) == [0.0, 0.5]


@pytest.mark.asyncio
async def test_embed_chunks_batches_documents() -> None:
    """Several chunks become one embed_documents call, in order."""
    embedder = _FakeEmbedder()
    chunks = [
        KnowledgeChunk(content="one", id="c1"),
        KnowledgeChunk(content="two", id="c2"),
    ]
    vectors = await embed_chunks(
        chunks,
        embedder,  # type: ignore[arg-type]
        settings={"dimensions": 3},
    )
    assert embedder.documents == [["one", "two"]]
    assert vectors == [[0.0, 0.5], [1.0, 0.5]]


@pytest.mark.asyncio
async def test_embed_chunks_skips_the_model_when_empty() -> None:
    """An empty chunk list does not call the embedder."""
    embedder = _FakeEmbedder()
    assert await embed_chunks([], embedder) == []  # type: ignore[arg-type]
    assert not embedder.documents
