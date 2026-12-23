"""Unit tests for Alembic-based database migrations."""

from collections.abc import Generator

import pytest
from alembic import command
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from pytest_mock import MockerFixture
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db_migrations import (
    _build_alembic_config,
    heal_null_positions,
    run_db_migrations,
)
from models.database.saved_prompts import SavedPrompt
from utils.saved_prompts import list_saved_prompts_by_user

# The RHDH 2.1 schema of saved_prompt, before the position column existed.
_OLD_TABLE_SQL = """
CREATE TABLE saved_prompt (
    id VARCHAR PRIMARY KEY,
    user_id VARCHAR,
    name VARCHAR(255),
    content TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
)
"""


@pytest.fixture(name="engine")
def engine_fixture() -> Generator[Engine, None, None]:
    """Provide an in-memory SQLite engine with StaticPool for inspection.

    Yields:
        Engine: Engine with no tables, sharing one connection across sessions.

    """
    new_engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    yield new_engine
    new_engine.dispose()


@pytest.fixture(name="old_schema_engine")
def old_schema_engine_fixture() -> Generator[Engine, None, None]:
    """Provide an in-memory SQLite engine with the pre-position saved_prompt table.

    Yields:
        Engine: Engine whose saved_prompt table matches the RHDH 2.1 schema
        (no position column, name uniqueness enforced via unique index).

    """
    old_engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with old_engine.begin() as connection:
        connection.execute(text(_OLD_TABLE_SQL))
        connection.execute(
            text("CREATE INDEX ix_saved_prompt_user_id ON saved_prompt (user_id)")
        )
        connection.execute(
            text(
                "CREATE UNIQUE INDEX uq_saved_prompt_user_name "
                "ON saved_prompt (user_id, name)"
            )
        )
    yield old_engine
    old_engine.dispose()


@pytest.fixture(name="modern_schema_engine")
def modern_schema_engine_fixture() -> Generator[Engine, None, None]:
    """Provide an in-memory SQLite engine with the current saved_prompt schema.

    Yields:
        Engine: Engine whose saved_prompt table matches the current model
        (position column present), as Base.metadata.create_all produces.

    """
    modern_engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SavedPrompt.__table__.create(modern_engine)
    yield modern_engine
    modern_engine.dispose()


def _insert_old_row(
    engine: Engine,
    prompt_id: str,
    user_id: str,
    name: str,
    created_at: str,
) -> None:
    """Insert a row into a pre-position saved_prompt table.

    Parameters:
        engine: Engine owning the old-schema table.
        prompt_id: Primary key of the row.
        user_id: Owner of the row.
        name: Display name of the prompt.
        created_at: Explicit creation timestamp (ISO-like string).

    """
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO saved_prompt (id, user_id, name, content, "
                "created_at, updated_at) "
                "VALUES (:id, :user_id, :name, :content, :created_at, :created_at)"
            ),
            {
                "id": prompt_id,
                "user_id": user_id,
                "name": name,
                "content": f"content of {name}",
                "created_at": created_at,
            },
        )


def _positions_by_id(engine: Engine) -> dict[str, int]:
    """Map every saved_prompt row id to its current position value.

    Parameters:
        engine: Engine owning the saved_prompt table.

    Returns:
        Dict keyed by row id with the stored position values.

    """
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT id, position FROM saved_prompt")
        ).fetchall()
    return dict(rows)


def _has_position_column(engine: Engine) -> bool:
    """Check whether the saved_prompt table has a position column.

    Parameters:
        engine: Engine owning the saved_prompt table.

    Returns:
        True if the position column exists.

    """
    inspector = inspect(engine)
    columns = {column["name"] for column in inspector.get_columns("saved_prompt")}
    return "position" in columns


def _current_revision(engine: Engine) -> str | None:
    """Read the single row of the alembic_version table.

    Parameters:
        engine: Engine owning the alembic_version table.

    Returns:
        The stored revision string, or None when the table is absent or empty.

    """
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one_or_none()


def _migrate(engine: Engine) -> None:
    """Stamp baseline and upgrade to head, as the startup runner will."""
    config = _build_alembic_config(engine)
    command.stamp(config, "0001")
    command.upgrade(config, "head")


def test_upgrade_creates_version_table_at_head(engine: Engine) -> None:
    """Upgrading an empty database reaches head without creating tables.

    ``Base.metadata.create_all`` owns table creation, so migrations on a
    database without the saved_prompt table are a no-op that only stamps
    the Alembic version.
    """
    command.upgrade(_build_alembic_config(engine), "head")

    assert "alembic_version" in inspect(engine).get_table_names()
    assert _current_revision(engine) == "0002"
    assert "saved_prompt" not in inspect(engine).get_table_names()


def test_upgrade_adds_position_column_to_old_table(
    old_schema_engine: Engine,
) -> None:
    """Old-table upgrade adds position and leaves no NULL values."""
    _insert_old_row(old_schema_engine, "p1", "user-123", "First", "2026-01-01 10:00:00")
    _insert_old_row(
        old_schema_engine, "p2", "user-123", "Second", "2026-01-02 10:00:00"
    )

    _migrate(old_schema_engine)

    assert _has_position_column(old_schema_engine)
    assert _current_revision(old_schema_engine) == "0002"
    positions = _positions_by_id(old_schema_engine)
    assert all(position is not None for position in positions.values())


def test_backfill_assigns_positions_newest_first_per_user(
    old_schema_engine: Engine,
) -> None:
    """Backfill gives each user 1..N ordered by created_at descending."""
    _insert_old_row(old_schema_engine, "oldest", "user-123", "A", "2026-01-01 10:00:00")
    _insert_old_row(old_schema_engine, "middle", "user-123", "B", "2026-01-02 10:00:00")
    _insert_old_row(old_schema_engine, "newest", "user-123", "C", "2026-01-03 10:00:00")
    _insert_old_row(
        old_schema_engine, "other-old", "user-456", "D", "2026-01-01 09:00:00"
    )
    _insert_old_row(
        old_schema_engine, "other-new", "user-456", "E", "2026-01-05 09:00:00"
    )

    _migrate(old_schema_engine)

    positions = _positions_by_id(old_schema_engine)
    assert positions["newest"] == 1
    assert positions["middle"] == 2
    assert positions["oldest"] == 3
    assert positions["other-new"] == 1
    assert positions["other-old"] == 2


def test_backfill_breaks_created_at_ties_by_id(
    old_schema_engine: Engine,
) -> None:
    """Rows with equal created_at are ordered by id ascending."""
    _insert_old_row(old_schema_engine, "id-z", "user-123", "A", "2026-01-01 10:00:00")
    _insert_old_row(old_schema_engine, "id-a", "user-123", "B", "2026-01-01 10:00:00")

    _migrate(old_schema_engine)

    positions = _positions_by_id(old_schema_engine)
    assert positions["id-a"] == 1
    assert positions["id-z"] == 2


def test_empty_old_table_gets_column(old_schema_engine: Engine) -> None:
    """An empty old table gets the column without any row changes."""
    _migrate(old_schema_engine)

    assert _has_position_column(old_schema_engine)
    assert not _positions_by_id(old_schema_engine)


def test_upgrade_skips_alter_when_column_already_present(
    modern_schema_engine: Engine,
) -> None:
    """Fresh installs (create_all made position) must not re-run the ALTER."""
    with modern_schema_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO saved_prompt (id, user_id, name, content, position) "
                "VALUES ('p1', 'user-123', 'A', 'content', 7)"
            )
        )

    _migrate(modern_schema_engine)

    assert _positions_by_id(modern_schema_engine) == {"p1": 7}
    assert _current_revision(modern_schema_engine) == "0002"


def test_downgrade_drops_position_column(old_schema_engine: Engine) -> None:
    """Downgrading 0002 restores the pre-position schema."""
    _insert_old_row(old_schema_engine, "p1", "user-123", "A", "2026-01-01 10:00:00")
    _migrate(old_schema_engine)
    assert _has_position_column(old_schema_engine)

    command.downgrade(_build_alembic_config(old_schema_engine), "0001")

    assert not _has_position_column(old_schema_engine)
    assert _current_revision(old_schema_engine) == "0001"
    with old_schema_engine.connect() as connection:
        rows = connection.execute(
            text("SELECT id, user_id, name, content FROM saved_prompt")
        ).fetchall()
    assert rows == [("p1", "user-123", "A", "content of A")]


def _seed_rows_with_null_positions(engine: Engine) -> None:
    """Seed a modern-schema table with positioned rows and NULL strays.

    Parameters:
        engine: Engine owning a modern saved_prompt table.

    """
    with engine.begin() as connection:
        for prompt_id, position, created_at in (
            ("p1", 1, "2026-01-01 10:00:00"),
            ("p2", 2, "2026-01-02 10:00:00"),
            ("p3-null", None, "2026-01-05 10:00:00"),
            ("p4-null", None, "2026-01-06 10:00:00"),
        ):
            connection.execute(
                text(
                    "INSERT INTO saved_prompt "
                    "(id, user_id, name, content, position, created_at, updated_at) "
                    "VALUES (:id, 'user-123', :name, 'c', :position, :ts, :ts)"
                ),
                {
                    "id": prompt_id,
                    "name": prompt_id,
                    "position": position,
                    "ts": created_at,
                },
            )


def test_run_migrates_unversioned_old_database(old_schema_engine: Engine) -> None:
    """A pre-Alembic deployment is stamped at baseline and migrated to head."""
    _insert_old_row(old_schema_engine, "oldest", "user-123", "A", "2026-01-01 10:00:00")
    _insert_old_row(old_schema_engine, "middle", "user-123", "B", "2026-01-02 10:00:00")
    _insert_old_row(old_schema_engine, "newest", "user-123", "C", "2026-01-03 10:00:00")

    run_db_migrations(old_schema_engine)

    assert _current_revision(old_schema_engine) == "0002"
    assert _has_position_column(old_schema_engine)
    positions = _positions_by_id(old_schema_engine)
    assert positions == {"newest": 1, "middle": 2, "oldest": 3}


def test_run_is_idempotent(old_schema_engine: Engine) -> None:
    """A second boot changes nothing and does not error."""
    _insert_old_row(old_schema_engine, "p1", "user-123", "A", "2026-01-01 10:00:00")
    _insert_old_row(old_schema_engine, "p2", "user-123", "B", "2026-01-02 10:00:00")
    run_db_migrations(old_schema_engine)
    after_first = _positions_by_id(old_schema_engine)

    run_db_migrations(old_schema_engine)

    assert _positions_by_id(old_schema_engine) == after_first
    assert _current_revision(old_schema_engine) == "0002"


def test_run_noop_when_table_missing(engine: Engine) -> None:
    """A database without the saved_prompt table is left untouched."""
    run_db_migrations(engine)

    assert "saved_prompt" not in inspect(engine).get_table_names()
    assert "alembic_version" not in inspect(engine).get_table_names()


def test_run_on_fresh_install_stamps_and_skips_alter(
    modern_schema_engine: Engine,
) -> None:
    """create_all output: stamped, ALTER skipped, revision at head."""
    with modern_schema_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO saved_prompt (id, user_id, name, content, position) "
                "VALUES ('p1', 'user-123', 'A', 'content', 7)"
            )
        )

    run_db_migrations(modern_schema_engine)

    assert _current_revision(modern_schema_engine) == "0002"
    assert _positions_by_id(modern_schema_engine) == {"p1": 7}


def test_run_heals_null_positions_on_modern_table(
    modern_schema_engine: Engine,
) -> None:
    """Rows written without a position during a rolling update heal on boot.

    Old-code pods serving during a rolling update insert rows with no
    position (their ORM predates the column). Every boot re-runs the
    backfill so such rows get positions appended after the user's current
    maximum instead of breaking the list endpoint.
    """
    _seed_rows_with_null_positions(modern_schema_engine)

    run_db_migrations(modern_schema_engine)

    # Existing positions are preserved; NULL rows are appended after the
    # user's maximum, newest first, deterministically.
    assert _positions_by_id(modern_schema_engine) == {
        "p1": 1,
        "p2": 2,
        "p4-null": 3,
        "p3-null": 4,
    }


def test_lazy_heal_matches_startup_backfill_ordering(
    modern_schema_engine: Engine,
    mocker: MockerFixture,
) -> None:
    """The lazy heal and the boot backfill assign identical positions.

    The stray-NULL heal rule exists twice — in SQL (boot backfill) and in
    Python (lazy heal on read) — so this test pins both implementations to
    the same outcome for identical input; drift between them would make a
    user's list order change across a reboot.
    """
    _seed_rows_with_null_positions(modern_schema_engine)
    backfill_engine = modern_schema_engine

    lazy_engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SavedPrompt.__table__.create(lazy_engine)
    try:
        _seed_rows_with_null_positions(lazy_engine)
        session_factory = sessionmaker(
            autocommit=False, autoflush=False, bind=lazy_engine
        )
        mocker.patch(
            "utils.saved_prompts.get_session",
            side_effect=session_factory,
        )

        run_db_migrations(backfill_engine)
        list_saved_prompts_by_user("user-123")

        assert _positions_by_id(backfill_engine) == _positions_by_id(lazy_engine)
    finally:
        lazy_engine.dispose()


def test_run_tolerates_concurrent_column_add(
    modern_schema_engine: Engine,
    mocker: MockerFixture,
) -> None:
    """A duplicate-column ALTER failure (another replica won the race) is tolerated.

    With multiple replicas booting concurrently, a second worker can add the
    position column between this worker's inspection and its ALTER; the
    loser's ALTER then fails with a duplicate-column error. The migration is
    idempotent, so the loser must continue (the backfill still runs) instead
    of crashing startup.
    """
    _seed_rows_with_null_positions(modern_schema_engine)

    # Fool revision 0002's inspector into reporting the pre-migration schema
    # (position hidden), so its ALTER hits the duplicate-column error.
    real_inspector = inspect(modern_schema_engine)
    original_get_columns = real_inspector.get_columns
    mocker.patch.object(
        real_inspector,
        "get_columns",
        side_effect=lambda table_name: [
            column
            for column in original_get_columns(table_name)
            if column["name"] != "position"
        ],
    )
    script = ScriptDirectory.from_config(_build_alembic_config(modern_schema_engine))
    revision_module = script.get_revision("0002").module
    mocker.patch.object(revision_module, "inspect", return_value=real_inspector)

    # Must not raise despite the ALTER hitting a duplicate-column error.
    run_db_migrations(modern_schema_engine)

    # The backfill still ran after tolerating the lost race.
    assert _positions_by_id(modern_schema_engine) == {
        "p1": 1,
        "p2": 2,
        "p4-null": 3,
        "p3-null": 4,
    }


def test_run_tolerates_concurrent_stamp(
    old_schema_engine: Engine,
    mocker: MockerFixture,
) -> None:
    """A stamp that loses the race (row already inserted) is tolerated.

    Concurrent replicas booting simultaneously can both observe an
    unversioned database; the worker whose stamp loses the race sees an
    integrity error, which is tolerated because the other worker's stamp
    already put the baseline revision in place.
    """
    _insert_old_row(old_schema_engine, "p1", "user-123", "A", "2026-01-01 10:00:00")
    real_stamp = command.stamp

    def racing_stamp(config, revision):  # type: ignore[no-untyped-def]
        """Perform the real stamp, then report the race the replica lost."""
        real_stamp(config, revision)
        raise IntegrityError("INSERT INTO alembic_version", {}, Exception("race"))

    mocker.patch("app.db_migrations.command.stamp", side_effect=racing_stamp)

    run_db_migrations(old_schema_engine)

    assert _current_revision(old_schema_engine) == "0002"
    assert _has_position_column(old_schema_engine)


def test_run_tolerates_concurrent_upgrade_version_race(
    modern_schema_engine: Engine,
    mocker: MockerFixture,
) -> None:
    """A replica with a stale version snapshot does not crash startup.

    The losing replica's Alembic context reads the pre-commit head (0001)
    after another replica already committed 0002; its version-row UPDATE
    then matches zero rows and Alembic raises CommandError (which is not a
    SQLAlchemyError). The runner must reconcile against the version table
    and continue rather than fail startup.
    """
    _migrate(modern_schema_engine)
    assert _current_revision(modern_schema_engine) == "0002"

    # Simulate the losing replica: Alembic's internal reads see the stale
    # pre-commit head while the version table already holds 0002.
    mocker.patch.object(MigrationContext, "get_current_heads", return_value=("0001",))

    # Must not raise despite the version-row UPDATE matching zero rows.
    run_db_migrations(modern_schema_engine)

    assert _current_revision(modern_schema_engine) == "0002"


def test_heal_returns_count_of_healed_rows(modern_schema_engine: Engine) -> None:
    """Healing reports the number of rows healed.

    SQLite cannot determine a rowcount for the backfill UPDATE (it reports
    -1), so the count must come from counting the NULL rows in the same
    transaction, keeping the heal log line meaningful on both dialects.
    """
    _seed_rows_with_null_positions(modern_schema_engine)

    assert heal_null_positions(modern_schema_engine) == 2


def test_heal_returns_zero_when_nothing_to_heal(modern_schema_engine: Engine) -> None:
    """No NULL rows means the heal reports 0, not the driver's -1 sentinel."""
    _seed_rows_with_null_positions(modern_schema_engine)
    run_db_migrations(modern_schema_engine)

    assert heal_null_positions(modern_schema_engine) == 0
