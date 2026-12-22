"""Shared models for A2A task artifact evidence metadata."""

from typing import Literal, Optional

from pydantic import AnyUrl, BaseModel, Field


class A2AEvidenceDocument(BaseModel):
    """A document retrieved while generating an A2A task artifact."""

    source: str = Field(description="Knowledge source or MCP connector identifier")
    document_id: Optional[str] = Field(
        default=None,
        description="Provider document identifier, when available",
    )
    title: Optional[str] = Field(
        default=None,
        description="Document title, when available",
    )
    url: Optional[AnyUrl] = Field(
        default=None,
        description="Document URL, when available",
    )
    support: Literal["retrieved", "cited"] = Field(
        default="retrieved",
        description="Whether the document was retrieved or explicitly cited",
    )


class A2AEvidence(BaseModel):
    """Evidence metadata attached to a final A2A task artifact."""

    schema_version: Literal[1] = Field(
        default=1,
        description="Version of the A2A evidence metadata envelope",
    )
    status: Literal["available", "unavailable", "not_configured"] = Field(
        description="Whether retrieval evidence is available",
    )
    retrieved_by: Literal["rag_tool", "inline_rag", "mcp", "none"] = Field(
        description="Primary mechanism that produced the evidence",
    )
    documents: list[A2AEvidenceDocument] = Field(
        default_factory=list,
        description="Deduplicated documents retrieved for the task",
    )
    reason: Optional[str] = Field(
        default=None,
        description="Explanation when evidence is unavailable or not configured",
    )
