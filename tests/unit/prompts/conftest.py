"""Shared fixtures for prompts unit tests."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Optional

import pytest
from pytest_mock import MockerFixture
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from models.database.base import Base
from models.database.prompts import Prompt, PromptVersion

CATALOG_PROMPT_ID = "pmpt_testing"
CATALOG_CREATED_BY = "test-user"
CATALOG_TEMPLATE_V1 = "Hello {{name}}! {{greeting}}!"
CATALOG_VARIABLES_V1 = ["name", "greeting"]
CATALOG_TEMPLATE_V2 = "{{a}} {{b}}"
CATALOG_VARIABLES_V2 = ["a", "b"]


def seed_catalog_prompt(
    session: Session, with_v2: bool = False
) -> tuple[Prompt, PromptVersion, Optional[PromptVersion]]:
    """Insert a catalog prompt with version 1, and version 2 when requested.

    Parameters:
        session: Active database session.
        with_v2: If True, also insert a second version.

    Returns:
        Prompt, version 1, and version 2 or None.

    """
    prompt = Prompt(
        id=CATALOG_PROMPT_ID, created_by=CATALOG_CREATED_BY, default_version=1
    )
    prompt_version_v1 = PromptVersion(
        prompt_id=CATALOG_PROMPT_ID,
        version=1,
        template=CATALOG_TEMPLATE_V1,
        variables=CATALOG_VARIABLES_V1,
    )
    session.add(prompt)
    session.add(prompt_version_v1)
    session.commit()
    session.refresh(prompt)
    session.refresh(prompt_version_v1)

    if with_v2:
        prompt_version_v2 = PromptVersion(
            prompt_id=CATALOG_PROMPT_ID,
            version=2,
            template=CATALOG_TEMPLATE_V2,
            variables=CATALOG_VARIABLES_V2,
        )
        session.add(prompt_version_v2)
        session.commit()
        session.refresh(prompt_version_v2)
        return (prompt, prompt_version_v1, prompt_version_v2)

    return (prompt, prompt_version_v1, None)


@pytest.fixture(name="sqlite_engine")
def sqlite_engine_fixture() -> Generator[Engine, None, None]:
    """Provide an in-memory SQLite engine with all tables created.

    Yields:
        Engine: A SQLAlchemy Engine bound to an in-memory SQLite database with
        tables created from Base.metadata.

    """
    engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture(name="db_session")
def db_session_fixture(
    mocker: MockerFixture, sqlite_engine: Engine
) -> Generator[Session, None, None]:
    """Provide a database session for tests.

    Parameters:
        sqlite_engine: In-memory SQLite engine fixture.

    Yields:
        Session: A SQLAlchemy Session bound to the test engine.

    """
    session_factory = sessionmaker(
        autocommit=False, autoflush=False, bind=sqlite_engine
    )
    session = session_factory()

    @contextmanager
    def mock_get_session() -> Generator[Session, None, None]:
        yield session

    mocker.patch("prompts.store.get_session", mock_get_session)

    try:
        yield session
    finally:
        session.close()
