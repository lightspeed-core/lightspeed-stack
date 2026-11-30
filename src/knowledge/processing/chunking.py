"""Split a :class:`~knowledge.types.KnowledgeDocument` into embeddable chunks."""

from __future__ import annotations

import uuid
from typing import Any, Optional, Protocol

from docling.chunking import HybridChunker
from docling.datamodel.base_models import InputFormat
from docling.document_converter import DocumentConverter

from knowledge.types import KnowledgeChunk, KnowledgeDocument


class _ConvertsMarkdown(Protocol):  # pylint: disable=too-few-public-methods
    """Subset of Docling's converter used to turn Markdown into a document."""

    def convert_string(
        self,
        content: str,
        *,
        format: InputFormat,  # pylint: disable=redefined-builtin
        name: str,
    ) -> Any:
        """Convert Markdown text into a Docling document."""


class _ChunksDocument(Protocol):
    """Subset of Docling's hybrid chunker used to emit contextualized text."""

    def chunk(self, *, dl_doc: Any) -> Any:
        """Yield chunks for a converted document."""

    def contextualize(self, chunk: Any) -> str:
        """Return the context-enriched text for one chunk."""


def chunk_document(
    document: KnowledgeDocument,
    *,
    chunker: Optional[_ChunksDocument] = None,
    converter: Optional[_ConvertsMarkdown] = None,
) -> list[KnowledgeChunk]:
    """Chunk ``document`` with Docling's hybrid chunker.

    ``document.content`` is treated as Markdown. Each returned chunk's
    ``content`` is the context-enriched text from
    :meth:`~docling.chunking.HybridChunker.contextualize`, which is what
    should be embedded. ``source`` is the document URL.

    Args:
        document: Source document whose content is Markdown.
        chunker: Optional preconfigured hybrid chunker. Defaults to
            Docling's :class:`~docling.chunking.HybridChunker`.
        converter: Optional document converter. Defaults to a Markdown-only
            converter so the PDF/OCR pipeline is not loaded.

    Returns:
        Chunks in document order. Empty when ``document.content`` is blank.

    """
    if not document.content.strip():
        return []

    active_converter = converter or DocumentConverter(allowed_formats=[InputFormat.MD])
    active_chunker = chunker or HybridChunker()
    conversion = active_converter.convert_string(
        document.content,
        format=InputFormat.MD,
        name=document.id,
    )

    chunks: list[KnowledgeChunk] = []
    for chunk in active_chunker.chunk(dl_doc=conversion.document):
        chunks.append(
            KnowledgeChunk(
                content=active_chunker.contextualize(chunk),
                source=document.url,
                id=str(uuid.uuid4()),
            )
        )
    return chunks
