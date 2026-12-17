"""Internal models for the versioned prompt catalog."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from models.database.prompts import PromptVersion as PromptVersionRow


class PromptVersion(BaseModel):
    """ORM prompt version plus whether it is the catalog default.

    Field names match ``PromptResourceResponse`` so handlers can dump this
    model into the API response.

    Attributes:
        prompt_id: Prompt identifier.
        version: Version number for this prompt.
        is_default: Whether this version is the default.
        prompt: Prompt text with placeholders.
        variables: Variable names used in the template.

    """

    model_config = ConfigDict(extra="forbid")

    prompt_id: str
    version: int
    is_default: bool
    prompt: str
    variables: list[str] = Field(default_factory=list)

    @classmethod
    def from_row(cls, row: PromptVersionRow, *, is_default: bool) -> Self:
        """Build an internal prompt version from a persisted row.

        Parameters:
            row: ORM prompt version row.
            is_default: Whether this version is the prompt's default.

        Returns:
            PromptVersion: Domain model with default-version metadata.

        """
        return cls(
            prompt_id=row.prompt_id,
            version=row.version,
            is_default=is_default,
            prompt=row.template,
            variables=list(row.variables or []),
        )

    @property
    def template(self) -> str:
        """Mustache template text (ORM field name used by rendering)."""
        return self.prompt
