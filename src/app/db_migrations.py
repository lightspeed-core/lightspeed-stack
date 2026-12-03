"""Alembic-based startup database migrations.

The service uses a hybrid schema-management scheme: fresh installations get
their tables from ``Base.metadata.create_all`` (see ``app.database``), while
changes to tables that already exist in deployed databases are handled by
versioned Alembic migrations in ``app.migrations``. The startup runner in
this module brings an existing database to the head revision: a database
created before Alembic adoption (no ``alembic_version`` table) is stamped
at the baseline revision first, and every migration is written to tolerate
the schema state ``create_all`` produces, so fresh and upgraded databases
converge on the same schema.

After the upgrade, the NULL-position heal runs on every boot: old-code pods
serving during a rolling update insert saved_prompt rows with no position
(their ORM predates the column), and the heal appends those rows after the
user's current maximum position. This is operational repair, not schema
migration, so it deliberately lives outside Alembic (which runs each
revision exactly once). The SQL matches revision 0002's backfill; the lazy
heal in ``utils.saved_prompts`` pins the same ordering.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from log import get_logger

logger = get_logger(__name__)

_MIGRATIONS_DIR = Path(__file__).parent / "migrations"

_BASELINE_REVISION = "0001"

_BACKFILL_POSITION_SQL = """
WITH user_max AS (
    SELECT user_id, COALESCE(MAX(position), 0) AS max_position
    FROM saved_prompt
    GROUP BY user_id
),
numbered AS (
    SELECT prompt.id,
           ROW_NUMBER() OVER (
               PARTITION BY prompt.user_id
               ORDER BY prompt.created_at DESC, prompt.id
           ) + user_max.max_position AS rn
    FROM saved_prompt AS prompt
    JOIN user_max ON user_max.user_id = prompt.user_id
    WHERE prompt.position IS NULL
)
UPDATE saved_prompt
SET position = (SELECT rn FROM numbered WHERE numbered.id = saved_prompt.id)
WHERE position IS NULL
"""


def _build_alembic_config(engine: Engine) -> Config:
    """Build an Alembic Config bound to the given engine programmatically.

    Parameters:
        engine: Database engine the migrations run against.

    Returns:
        Config with the script location pointing at the packaged migrations
        directory and the engine attached for ``env.py`` to use instead of
        creating its own connection.

    """
    config = Config()
    config.set_main_option("script_location", str(_MIGRATIONS_DIR))
    config.attributes["engine"] = engine
    return config


def _current_revision(engine: Engine) -> str | None:
    """Read the database's current Alembic revision.

    Reads the ``alembic_version`` table directly rather than through
    Alembic's MigrationContext, so race reconciliation always observes a
    fresh transaction's view of the table instead of a context that may
    hold a stale snapshot.

    Parameters:
        engine: Engine whose alembic_version table is inspected.

    Returns:
        The current revision string, or None when the database is
        unversioned (no alembic_version table, or the table is empty).

    """
    if "alembic_version" not in inspect(engine).get_table_names():
        return None
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one_or_none()


def _script_head(config: Config) -> str | None:
    """Read the head revision of the packaged migration scripts.

    Parameters:
        config: Alembic config pointing at the migrations directory.

    Returns:
        The head revision id, or None when the scripts have no head.

    """
    return ScriptDirectory.from_config(config).get_current_head()


def _stamp_baseline(config: Config, engine: Engine) -> None:
    """Stamp the baseline revision, tolerating a lost race with another replica.

    Parameters:
        config: Alembic config bound to the engine.
        engine: Engine whose version table is stamped.

    Raises:
        Exception: If the stamp fails and no other worker has stamped the
            baseline in the meantime; the service should fail startup
            rather than serve queries against a schema state it cannot
            reason about.

    """
    try:
        command.stamp(config, _BASELINE_REVISION)
    except (SQLAlchemyError, CommandError):
        if _current_revision(engine) is None:
            raise
        logger.info(
            "Alembic baseline was stamped concurrently by another worker; "
            "continuing with upgrade"
        )


def _upgrade_to_head(config: Config, engine: Engine) -> None:
    """Upgrade to the head revision, tolerating a lost version-row race.

    A replica whose Alembic context snapshotted the version table before
    another replica committed a newer revision sees its own version-row
    UPDATE match zero rows; Alembic raises CommandError (not a
    SQLAlchemyError). When reconciliation shows the database is already at
    head, the lost race is logged and startup continues.

    Parameters:
        config: Alembic config bound to the engine.
        engine: Engine whose version table is upgraded.

    Raises:
        alembic.util.exc.CommandError: If the upgrade fails and the
            database is not at head; the service should fail startup
            rather than serve queries against a schema the ORM cannot
            read.

    """
    try:
        command.upgrade(config, "head")
    except CommandError:
        if _current_revision(engine) != _script_head(config):
            raise
        logger.info(
            "Alembic head was reached concurrently by another worker; continuing"
        )


def heal_null_positions(engine: Engine) -> int:
    """Backfill saved_prompt rows with a NULL position.

    Runs on every boot: rows written without a position by old-code pods
    during a rolling update are appended after the user's current maximum
    position (newest first, ties broken by id), preserving the list
    endpoint's ordering. A no-op when no NULL rows exist.

    The healed-row count is taken by counting the NULL rows in the same
    transaction rather than from the UPDATE's rowcount: SQLite reports an
    undetermined rowcount (-1) for the backfill's correlated-subquery form,
    which would make the heal log line meaningless (or misleadingly
    negative) on that dialect.

    Parameters:
        engine: Engine owning the saved_prompt table.

    Returns:
        The number of rows healed.

    """
    with engine.begin() as connection:
        null_count = connection.execute(
            text("SELECT COUNT(*) FROM saved_prompt WHERE position IS NULL")
        ).scalar_one()
        if null_count:
            connection.execute(text(_BACKFILL_POSITION_SQL))
    return null_count


def run_db_migrations(engine: Engine) -> None:
    """Bring the database to the head Alembic revision and heal NULL positions.

    Stamps the baseline revision on databases that predate Alembic adoption
    (detected by the missing alembic_version table), upgrades to head, then
    re-runs the NULL-position heal. Safe on every boot: each step is
    idempotent, and concurrent replicas booting simultaneously are
    tolerated (the stamp, duplicate-column, and version-row races).

    Parameters:
        engine: Database engine to migrate (from ``app.database.get_engine``).

    Raises:
        sqlalchemy.exc.SQLAlchemyError: If a migration step fails for a
            reason other than a lost race with another worker; the service
            should fail startup rather than serve queries against a schema
            the ORM cannot read.

    """
    inspector = inspect(engine)
    if "saved_prompt" not in inspector.get_table_names():
        logger.debug("saved_prompt table absent; nothing to migrate")
        return

    config = _build_alembic_config(engine)
    if _current_revision(engine) is None:
        _stamp_baseline(config, engine)
    _upgrade_to_head(config, engine)

    healed = heal_null_positions(engine)
    if healed:
        logger.info("Healed %s saved_prompt rows with NULL position", healed)
