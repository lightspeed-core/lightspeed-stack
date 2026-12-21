"""Split a :class:`~knowledge.types.KnowledgeDocument` into embeddable chunks."""

from __future__ import annotations

import uuid
from typing import Optional

from docling.datamodel.base_models import InputFormat
from docling.document_converter import DocumentConverter
from docling_core.transforms.chunker.base import BaseChunker
from docling_core.transforms.chunker.hybrid_chunker import HybridChunker

from knowledge.types import KnowledgeChunk, KnowledgeDocument


def chunk_document(
    document: KnowledgeDocument,
    *,
    chunker: Optional[BaseChunker] = None,
    converter: Optional[DocumentConverter] = None,
) -> list[KnowledgeChunk]:
    """Chunk ``document`` with Docling's hybrid chunker.

    ``document.content`` is treated as Markdown. Each returned chunk's
    ``content`` is the context-enriched text from
    :meth:`~docling_core.transforms.chunker.base.BaseChunker.contextualize`,
    which is what should be embedded. ``source`` is the document source.
    ``metadata`` records the document id and the document's metadata.

    Args:
        document: Source document whose content is Markdown.
        chunker: Optional chunker. Defaults to
            :class:`~docling_core.transforms.chunker.hybrid_chunker.HybridChunker`.
        converter: Optional
            :class:`~docling.document_converter.DocumentConverter`. Defaults
            to a Markdown-only converter so the PDF/OCR pipeline is not
            loaded.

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
                source=document.source,
                id=str(uuid.uuid4()),
                metadata={
                    "document_id": document.id,
                    "document_metadata": document.metadata,
                },
            )
        )
    return chunks
