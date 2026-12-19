"""Alembic migration environment for the Lightspeed Core Stack database.

Supports online mode only: the service runs migrations programmatically at
startup, passing its configured engine through ``config.attributes``; the
developer CLI (``alembic`` with the repository-root ``alembic.ini``) falls
back to the ``sqlalchemy.url`` set there. Offline mode (``--sql``) is not
supported because migrations must inspect the live schema to stay
compatible with the ``create_all``-managed baseline.
"""

# alembic.context is a proxy populated at env.py execution time, so pylint
# cannot see its members statically.
# pylint: disable=no-member
from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from models.database.base import Base


def run_migrations_online() -> None:
    """Run migrations in online mode against the configured engine."""
    engine: Engine | None = context.config.attributes.get("engine")
    if engine is None:
        url = context.config.get_main_option("sqlalchemy.url")
        if url is None:
            raise ValueError(
                "No engine in config.attributes and no sqlalchemy.url set; "
                "cannot run migrations"
            )

        engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise NotImplementedError(
        "Offline mode is not supported; migrations run online only."
    )
run_migrations_online()
