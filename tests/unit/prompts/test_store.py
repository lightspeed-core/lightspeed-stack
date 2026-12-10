"""Unit tests for prompts store operations."""

import pytest
from sqlalchemy.orm import Session

from models.database.prompts import Prompt, PromptVersion
from prompts.exceptions import (
    PromptNotFoundError,
    PromptValidationError,
    PromptVersionNotFoundError,
)
from prompts.store import (
    create_prompt,
    delete_prompt,
    get_prompt,
    list_prompts,
    update_prompt,
)
from tests.unit.prompts.conftest import (
    CATALOG_CREATED_BY,
    CATALOG_TEMPLATE_V1,
    CATALOG_TEMPLATE_V2,
    CATALOG_VARIABLES_V1,
    CATALOG_VARIABLES_V2,
    seed_catalog_prompt,
)

DUMMY_CREATE_PROMPT_PARAMS = (
    CATALOG_TEMPLATE_V1,
    CATALOG_VARIABLES_V1,
    CATALOG_CREATED_BY,
)
DUMMY_UPDATE_PROMPT_PARAMS = (CATALOG_TEMPLATE_V2, CATALOG_VARIABLES_V2)


class TestPromptStoreOperation:
    """Test cases for prompt store CRUD operations."""

    def test_create_prompt(self, db_session: Session) -> None:
        """Test creating a prompt inserts both Prompt and PromptVersion rows."""
        template, variables, created_by = DUMMY_CREATE_PROMPT_PARAMS

        prompt_version = create_prompt(*DUMMY_CREATE_PROMPT_PARAMS)

        # Prompt
        prompt_qy_result = (
            db_session.query(Prompt).filter_by(id=prompt_version.prompt_id).all()
        )
        assert len(prompt_qy_result) == 1
        prompt_in_db = prompt_qy_result[0]

        assert prompt_in_db.created_by == created_by
        assert prompt_in_db.default_version == 1

        # PromptVersion
        prompt_version_qy_result = (
            db_session.query(PromptVersion)
            .filter_by(prompt_id=prompt_version.prompt_id)
            .all()
        )
        assert len(prompt_version_qy_result) == 1
        prompt_version_in_db = prompt_version_qy_result[0]

        assert prompt_version_in_db.template == template
        assert prompt_version_in_db.variables == variables
        assert prompt_version_in_db.version == 1

    def test_create_prompt_with_invalid_variables(self, db_session: Session) -> None:
        """Test creating a prompt with duplicate variables raises PromptValidationError."""
        _ = db_session
        template, _, created_by = DUMMY_CREATE_PROMPT_PARAMS
        variables = ["name", "name"]
        with pytest.raises(PromptValidationError, match="duplicate names"):
            create_prompt(template, variables, created_by)

    def test_create_prompt_with_empty_template(self, db_session: Session) -> None:
        """Test creating a prompt with empty template raises PromptValidationError."""
        _ = db_session
        with pytest.raises(PromptValidationError, match="must not be empty"):
            create_prompt("", ["name"], CATALOG_CREATED_BY)

    def test_get_prompt(self, db_session: Session) -> None:
        """Test retrieving a prompt by default version and by explicit version."""
        prompt, expected_pv_v1, expected_pv_v2 = seed_catalog_prompt(db_session, True)
        assert expected_pv_v2 is not None

        # Version 1 (catalog default)
        prompt_version_v1 = get_prompt(prompt.id)
        assert prompt_version_v1.is_default is True
        assert prompt_version_v1.version == expected_pv_v1.version
        assert prompt_version_v1.prompt == expected_pv_v1.template
        assert prompt_version_v1.variables == expected_pv_v1.variables
        assert prompt_version_v1.prompt_id == expected_pv_v1.prompt_id

        # Version 1 requested explicitly is still the default
        explicit_default = get_prompt(prompt.id, expected_pv_v1.version)
        assert explicit_default.is_default is True
        assert explicit_default.version == expected_pv_v1.version

        # Version 2
        prompt_version_v2 = get_prompt(prompt.id, expected_pv_v2.version)
        assert prompt_version_v2.is_default is False
        assert prompt_version_v2.version == expected_pv_v2.version
        assert prompt_version_v2.prompt == expected_pv_v2.template
        assert prompt_version_v2.variables == expected_pv_v2.variables
        assert prompt_version_v2.prompt_id == expected_pv_v2.prompt_id

    def test_get_prompt_with_invalid_version(self, db_session: Session) -> None:
        """Test retrieving a nonexistent version raises PromptVersionNotFoundError."""
        prompt, _, _ = seed_catalog_prompt(db_session)

        with pytest.raises(
            PromptVersionNotFoundError,
            match=r"Version \d+ of prompt id=\bpmpt_\w+ not found",
        ):
            get_prompt(prompt.id, 101)

    def test_get_prompt_with_nonexistent_id(self, db_session: Session) -> None:
        """Test retrieving a prompt with a nonexistent id raises PromptNotFoundError."""
        seed_catalog_prompt(db_session)

        with pytest.raises(
            PromptNotFoundError, match=r"Prompt id=\bpmpt_\w+ not found"
        ):
            get_prompt("pmpt_nonexistent")

    def test_get_prompt_missing_id_with_explicit_version(
        self, db_session: Session
    ) -> None:
        """Missing prompt id yields PromptNotFoundError even when version is set."""
        seed_catalog_prompt(db_session)

        with pytest.raises(
            PromptNotFoundError, match=r"Prompt id=\bpmpt_\w+ not found"
        ):
            get_prompt("pmpt_nonexistent", 2)

    def test_update_prompt(self, db_session: Session) -> None:
        """Test updating a prompt appends an immutable version and optionally sets default."""
        prompt, pv_1, _ = seed_catalog_prompt(db_session)
        template_v2, variables_v2 = DUMMY_UPDATE_PROMPT_PARAMS

        # Since the session is not closed during the entire test, we need to save the values
        # before the operation for the comparison. Otherwise, we will always get the newest
        # values by the lazily reload.
        ori_default_version = prompt.default_version

        cur_pmpt_version_counts = (
            db_session.query(PromptVersion).filter_by(prompt_id=prompt.id).count()
        )
        # Only one PromptVersion exist before the update
        assert cur_pmpt_version_counts == 1

        pv_2 = update_prompt(prompt.id, *DUMMY_UPDATE_PROMPT_PARAMS, 1)

        # Without default=True, the default_version should stay the same
        assert prompt.default_version == ori_default_version

        cur_pmpt_version_counts = (
            db_session.query(PromptVersion).filter_by(prompt_id=prompt.id).count()
        )
        # update_prompt creates a new PromptVersion in the database
        assert cur_pmpt_version_counts == 2

        assert pv_2.version == pv_1.version + 1
        assert pv_2.prompt_id == prompt.id
        assert pv_2.template == template_v2
        assert pv_2.variables == variables_v2

        template_v3, variables_v3 = ("{{c}} {{d}}", ["c", "d"])
        pv_3 = update_prompt(prompt.id, template_v3, variables_v3, pv_2.version, True)
        # With default=True, the default version should be updated to the new version
        assert prompt.default_version == pv_3.version

        assert pv_3.template == template_v3
        assert pv_3.variables == variables_v3

    def test_update_prompt_with_nonexistent_base_version(
        self, db_session: Session
    ) -> None:
        """Test updating from a missing version raises PromptVersionNotFoundError."""
        prompt, _, _ = seed_catalog_prompt(db_session)

        with pytest.raises(
            PromptVersionNotFoundError,
            match=r"Version \d+ of prompt id=\bpmpt_\w+ not found",
        ):
            update_prompt(prompt.id, "{{x}} {{y}}", ["x", "y"], 999)

    def test_update_prompt_with_no_prompt_version_exists(
        self, db_session: Session
    ) -> None:
        """Test updating a prompt with no existing versions raises PromptNotFoundError."""
        prompt, _, _ = seed_catalog_prompt(db_session)

        db_session.query(PromptVersion).filter_by(prompt_id=prompt.id).delete()

        with pytest.raises(
            PromptNotFoundError, match=r"Prompt id=\bpmpt_\w+ not found"
        ):
            update_prompt(prompt.id, "{{x}} {{y}}", ["x", "y"], 1)

    def test_update_prompt_with_no_prompt_exists_when_default_is_set_to_true(
        self, db_session: Session
    ) -> None:
        """Test updating with default=True when prompt is deleted raises PromptNotFoundError."""
        prompt, _, _ = seed_catalog_prompt(db_session)

        db_session.query(Prompt).filter_by(id=prompt.id).delete()

        with pytest.raises(
            PromptNotFoundError, match=r"Prompt id=\bpmpt_\w+ not found"
        ):
            update_prompt(prompt.id, "{{x}} {{y}}", ["x", "y"], 1, True)

    def test_update_prompt_with_duplicate_variables(self, db_session: Session) -> None:
        """Test updating a prompt with duplicate variables raises PromptValidationError."""
        prompt, _, _ = seed_catalog_prompt(db_session)

        with pytest.raises(PromptValidationError, match="duplicate names"):
            update_prompt(prompt.id, "{{x}} {{x}}", ["x", "x"], 1)

    def test_update_prompt_with_empty_template(self, db_session: Session) -> None:
        """Test updating a prompt with empty template raises PromptValidationError."""
        prompt, _, _ = seed_catalog_prompt(db_session)

        with pytest.raises(PromptValidationError, match="must not be empty"):
            update_prompt(prompt.id, "", ["x"], 1)

    def test_list_prompts(self, db_session: Session) -> None:
        """Test listing prompts returns each prompt's default version."""
        prompt, pv_v1, _ = seed_catalog_prompt(db_session, True)

        listed = list_prompts()

        assert len(listed) == 1
        assert listed[0].prompt_id == prompt.id
        assert listed[0].version == prompt.default_version
        assert listed[0].prompt == pv_v1.template
        assert listed[0].is_default is True
        assert listed[0].variables == pv_v1.variables

    def test_list_prompts_empty(self, db_session: Session) -> None:
        """Test listing prompts returns an empty list when no prompts exist."""
        _ = db_session
        prompts = list_prompts()

        assert len(prompts) == 0

    def test_delete_prompt(self, db_session: Session) -> None:
        """Test deleting a prompt removes the prompt and all its versions."""
        prompt, _, _ = seed_catalog_prompt(db_session, True)

        prompt_counts = db_session.query(Prompt).filter_by(id=prompt.id).count()
        prompt_version_counts = (
            db_session.query(PromptVersion).filter_by(prompt_id=prompt.id).count()
        )

        assert prompt_counts == 1
        assert prompt_version_counts == 2

        assert delete_prompt(prompt.id) is True

        prompt_counts = db_session.query(Prompt).filter_by(id=prompt.id).count()
        prompt_version_counts = (
            db_session.query(PromptVersion).filter_by(prompt_id=prompt.id).count()
        )

        assert prompt_counts == 0
        assert prompt_version_counts == 0

    def test_delete_prompt_with_nonexistent_prompt_id(
        self, db_session: Session
    ) -> None:
        """Test deleting a nonexistent prompt returns False."""
        seed_catalog_prompt(db_session)

        assert delete_prompt("pmpt_nonexistent") is False
