"""Baseline revision: schema owned by Base.metadata.create_all before Alembic adoption.

Revision ID: 0001
Revises:
Create Date: 2026-12-02

Databases that predate Alembic adoption (and fresh installs, whose tables
come from ``Base.metadata.create_all``) are stamped at this revision; it
performs no DDL of its own.
"""

# pylint: disable=invalid-name

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """No-op: the baseline schema is created by Base.metadata.create_all."""


def downgrade() -> None:
    """No-op: the baseline schema is managed by create_all, not by Alembic."""
