"""Unit tests for render_prompt."""

from sqlalchemy.orm import Session

from models.database.prompts import Prompt, PromptVersion
from prompts.render import render_prompt
from responses.models import ResponsePrompt
from tests.unit.prompts.conftest import (
    CATALOG_CREATED_BY,
    CATALOG_PROMPT_ID,
    seed_catalog_prompt,
)


class TestRenderPrompt:
    """Tests for looking up a stored prompt and rendering it."""

    def test_omitted_prompt_returns_none(self) -> None:
        """No stored prompt reference yields no rendered instructions."""
        assert render_prompt(None) is None

    def test_renders_default_version(self, db_session: Session) -> None:
        """Omitted version uses the catalog default."""
        seed_catalog_prompt(db_session, True)
        result = render_prompt(
            ResponsePrompt(
                id=CATALOG_PROMPT_ID,
                variables={"name": "Alice", "greeting": "Hi"},
            )
        )
        assert result == "Hello Alice! Hi!"

    def test_renders_explicit_version(self, db_session: Session) -> None:
        """An explicit version renders that stored template."""
        seed_catalog_prompt(db_session, True)
        result = render_prompt(
            ResponsePrompt(
                id=CATALOG_PROMPT_ID,
                version=2,
                variables={"a": "one", "b": "two"},
            )
        )
        assert result == "one two"

    def test_omitted_variables_when_none_declared(self, db_session: Session) -> None:
        """Omitted variables render when the template declares none."""
        db_session.add(
            Prompt(
                id=CATALOG_PROMPT_ID,
                created_by=CATALOG_CREATED_BY,
                default_version=1,
            )
        )
        db_session.add(
            PromptVersion(
                prompt_id=CATALOG_PROMPT_ID,
                version=1,
                template="Be helpful.",
                variables=[],
            )
        )
        db_session.commit()

        assert render_prompt(ResponsePrompt(id=CATALOG_PROMPT_ID)) == "Be helpful."
