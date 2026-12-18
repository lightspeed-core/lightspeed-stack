"""Shared types for knowledge capability."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

KnowledgeReadinessStatus = Literal["ready", "degraded", "not_ready"]
"""Common readiness codes; backends may use additional `status` strings."""


@dataclass(frozen=True)
class KnowledgeReadiness:
    """Operational readiness of a knowledge source.

    ``status`` is an open-ended code: use ``"ready"``, ``"degraded"``, or
    ``"not_ready"``.
    """

    status: KnowledgeReadinessStatus
    """Readiness code; commonly one of ``KnowledgeReadinessStatus``."""

    message: str = ""
    """Human-readable summary for operators and logs."""


@dataclass(frozen=True)
class KnowledgeChunk:
    """A chunk of knowledge."""

    content: str
    """The chunk's text."""

    id: str
    """The chunk's unique identifier."""

    source: Optional[str] = None
    """The chunk's source."""

    metadata: Mapping[str, Any] = field(default_factory=dict)
    """Optional backend-specific metadata carried alongside the chunk."""


@dataclass(frozen=True)
class KnowledgeDocument:
    """A document of knowledge."""

    id: str
    """The document's unique identifier."""

    url: Optional[str] = None
    """The document's URL."""

    title: Optional[str] = None
    """The document's title."""

    content: Optional[str] = None
    """The document's text."""

    source: Optional[str] = None
    """The documents's source."""

    metadata: Mapping[str, Any] = field(default_factory=dict)
    """Optional backend-specific metadata carried alongside the chunk."""


@dataclass(frozen=True)
class KnowledgeMatch:
    """One scored knowledge-search result."""

    chunk: KnowledgeChunk
    """The matched chunk's text."""

    document: KnowledgeDocument
    """The document that the match was found in."""

    score: float
    """Similarity score for this match; higher is more relevant."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    """Unique identifier for this match."""

    @property
    def content(self) -> str:
        """The matched chunk's text."""
        return self.chunk.content

    @property
    def source(self) -> Optional[str]:
        """The source of the match."""
        return self.document.source or self.chunk.source

    @property
    def metadata(self) -> Mapping[str, Any]:
        """The metadata of the match."""
        return {**self.document.metadata, **self.chunk.metadata}
