"""Add the position column to saved_prompt.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-02

Adds the per-user ordering column to deployments whose saved_prompt table
predates it, and backfills every row with a NULL position: each user's
prompts are numbered 1..N by ``created_at`` descending (preserving the
pre-migration newest-first list order), with ties broken by ``id``. Fresh
installments, whose tables come from ``Base.metadata.create_all``, already
have the column; the ALTER is skipped for them and only the backfill runs.

Concurrent replicas booting simultaneously can both observe the
pre-migration schema; the worker whose ALTER loses the race sees a
duplicate-column error, which is tolerated so the migration continues with
the backfill.
"""

# pylint: disable=invalid-name

# This migration is intentionally self-contained (no application imports):
# revision scripts are frozen history and must not depend on modules that
# evolve after the revision is written.
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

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


def _is_duplicate_column_error(exc: OperationalError) -> bool:
    """Check whether an ALTER failure means another worker added the column.

    Parameters:
        exc: The OperationalError raised by the ALTER TABLE.

    Returns:
        True on the duplicate-column errors of either supported dialect:
        SQLite's ``duplicate column name: position`` and PostgreSQL's
        ``column "position" of relation "saved_prompt" already exists``.

    """
    message = str(getattr(exc, "orig", exc)).lower()
    return "duplicate column name" in message or (
        'column "position"' in message and "already exists" in message
    )


def upgrade() -> None:
    """Add saved_prompt.position and backfill NULL rows."""
    bind = op.get_bind()
    if "saved_prompt" not in inspect(bind).get_table_names():
        # create_all owns table creation; a database without the table is
        # not ours to alter (the startup runner returns earlier, this guard
        # keeps direct `alembic upgrade head` safe too).
        return
    columns = {column["name"] for column in inspect(bind).get_columns("saved_prompt")}
    if "position" not in columns:
        try:
            op.add_column(
                "saved_prompt",
                sa.Column("position", sa.Integer(), nullable=True),
            )
        except OperationalError as exc:
            if not _is_duplicate_column_error(exc):
                raise
    op.execute(_BACKFILL_POSITION_SQL)


def downgrade() -> None:
    """Remove saved_prompt.position, restoring the pre-migration schema."""
    op.drop_column("saved_prompt", "position")
