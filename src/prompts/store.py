"""Store operations for the versioned prompt catalog."""

from typing import Optional
from uuid import uuid4

from sqlalchemy import func

from app.database import get_session
from log import get_logger
from models.database.prompts import Prompt
from models.database.prompts import PromptVersion as PromptVersionRow
from prompts.exceptions import PromptNotFoundError, PromptVersionNotFoundError
from prompts.models import PromptVersion
from prompts.template import validate_template

logger = get_logger(__name__)


def create_prompt(
    template: str, variables: list[str], created_by: str
) -> PromptVersion:
    """Create a new prompt with its initial version.

    Parameters:
        template: Mustache template text.
        variables: Declared variable names for the template.
        created_by: User id of the authenticated creator.

    Returns:
        PromptVersion: The initial version row.

    Raises:
        PromptValidationError: If the template is empty, contains invalid
            placeholder names, has duplicate or invalid variable names,
            or has undeclared placeholders.

    """
    validate_template(template, variables)

    prompt_id = f"pmpt_{uuid4()}"
    version = 1

    with get_session() as session:
        prompt = Prompt(id=prompt_id, created_by=created_by, default_version=version)
        prompt_version = PromptVersionRow(
            prompt_id=prompt_id, version=version, template=template, variables=variables
        )

        session.add(prompt)
        session.add(prompt_version)
        session.commit()
        logger.debug("Created prompt id=%s with version %s", prompt_id, version)
        session.refresh(prompt_version)

        return PromptVersion.from_row(prompt_version, is_default=True)


def get_prompt(prompt_id: str, version: Optional[int] = None) -> PromptVersion:
    """Retrieve a prompt version by identifier.

    When version is None the prompt's default version is used.

    Parameters:
        prompt_id: The prompt identifier.
        version: Specific version number, or None for the default.

    Returns:
        PromptVersion: The matching version with default-version metadata.

    Raises:
        PromptNotFoundError: If the prompt does not exist.
        PromptVersionNotFoundError: If the requested version does not exist.

    """
    with get_session() as session:
        prompt = session.query(Prompt).filter_by(id=prompt_id).first()
        if prompt is None:
            logger.debug("Prompt id=%s not found", prompt_id)
            raise PromptNotFoundError(prompt_id)

        if version is None:
            version = prompt.default_version

        prompt_version = (
            session.query(PromptVersionRow)
            .filter_by(prompt_id=prompt_id, version=version)
            .first()
        )

        if prompt_version is None:
            logger.debug("Version %s of prompt id=%s not found", version, prompt_id)
            raise PromptVersionNotFoundError(prompt_id, version)

        return PromptVersion.from_row(
            prompt_version,
            is_default=prompt_version.version == prompt.default_version,
        )


def list_prompts() -> list[PromptVersion]:
    """List the default version row for each prompt in the catalog.

    Returns:
        list[PromptVersion]: Default version for every prompt, with
        is_default set to True.

    """
    with get_session() as session:
        return [
            PromptVersion.from_row(row, is_default=True)
            for row in session.query(PromptVersionRow)
            .join(Prompt, Prompt.id == PromptVersionRow.prompt_id)
            .filter(PromptVersionRow.version == Prompt.default_version)
            .all()
        ]


def update_prompt(
    prompt_id: str,
    template: str,
    variables: list[str],
    version: int,
    default: bool = False,
) -> PromptVersion:
    """Create a new immutable version for an existing prompt.

    Parameters:
        prompt_id: The prompt identifier.
        template: Mustache template text for the new version.
        variables: Declared variable names for the template.
        version: Current version being updated; must already exist.
        default: If True, set the new version as the prompt's default.

    Returns:
        PromptVersion: The newly created version row.

    Raises:
        PromptNotFoundError: If the prompt does not exist.
        PromptVersionNotFoundError: If the requested base version does not exist.
        PromptValidationError: If the template is empty, contains invalid
            placeholder names, has duplicate or invalid variable names,
            or has undeclared placeholders.

    """
    validate_template(template, variables)

    with get_session() as session:
        prompt = session.query(Prompt).filter_by(id=prompt_id).first()
        if prompt is None:
            logger.debug("Prompt id=%s not found", prompt_id)
            raise PromptNotFoundError(prompt_id)

        max_prompt_version = (
            session.query(PromptVersionRow)
            .filter_by(prompt_id=prompt_id)
            .order_by(PromptVersionRow.version.desc())
            .first()
        )
        if max_prompt_version is None:
            logger.debug("No available version found for prompt id=%s", prompt_id)
            raise PromptNotFoundError(prompt_id)

        base_version = (
            session.query(PromptVersionRow)
            .filter_by(prompt_id=prompt_id, version=version)
            .first()
        )
        if base_version is None:
            logger.debug("Version %s of prompt id=%s not found", version, prompt_id)
            raise PromptVersionNotFoundError(prompt_id, version)

        prompt_version = PromptVersionRow(
            prompt_id=prompt_id,
            version=max_prompt_version.version + 1,
            template=template,
            variables=variables,
        )
        session.add(prompt_version)
        logger.debug(
            "Created version %s for prompt id=%s", prompt_version.version, prompt_id
        )

        if default:
            prompt.default_version = prompt_version.version
        prompt.updated_at = func.now()

        session.commit()
        session.refresh(prompt_version)

        return PromptVersion.from_row(prompt_version, is_default=default)


def delete_prompt(prompt_id: str) -> bool:
    """Delete a prompt and all its versions.

    Parameters:
        prompt_id: The prompt identifier.

    Returns:
        True when a prompt was deleted, False when the id was not found.

    """
    with get_session() as session:
        prompt = session.query(Prompt).filter_by(id=prompt_id).first()
        if prompt is None:
            return False

        # This cover the situation when FK enforcement is not on
        session.query(PromptVersionRow).filter_by(prompt_id=prompt_id).delete()
        session.delete(prompt)
        session.commit()
        logger.debug("Deleted prompt id=%s", prompt_id)
        return True
