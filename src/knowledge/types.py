"""Shared types for knowledge capability."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

KnowledgeReadinessStatus = Literal["ready", "degraded", "not_ready"]
"""Common readiness codes; backends may use additional `status` strings."""


@dataclass(frozen=True)
class KnowledgeMatch:
    """One scored knowledge-search result."""

    content: str
    """The matched chunk's text."""

    score: float
    """Similarity score for this match; higher is more relevant."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    """Unique identifier for this match."""

    source: Optional[str] = None
    """Optional citation identifier (e.g. a document URI), for grounding."""

    metadata: Mapping[str, Any] = field(default_factory=dict)
    """Optional backend-specific metadata carried alongside the match."""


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
class KnowledgeDocument:
    """A document to chunk, embed, and store in a knowledge source."""

    content: str
    """Document text, treated as Markdown."""

    url: str
    """Citation string, usually the upload filename."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    """Unique identifier for this document."""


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
class VectorStoreDetails:
    """Name, expiry, and usage recorded for one runtime vector store."""

    id: str
    """Public source name, ``dynamic-<store name>``."""

    name: str
    """Display name from the create or rename request."""

    created_at: int
    """Unix timestamp when the store was created."""

    last_active_at: Optional[int]
    """Unix timestamp of the last write, or None when unset."""

    expires_at: Optional[int]
    """Unix expiry timestamp. Stored and not swept."""

    usage_bytes: int
    """UTF-8 size of the store's chunk text."""

    metadata: dict[str, Any]
    """Caller metadata stored with the store."""
