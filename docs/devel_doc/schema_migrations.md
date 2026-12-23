# Database Schema Migrations

The service uses a **hybrid** schema-management scheme:

- **Fresh installations** get their tables from `Base.metadata.create_all`
  (`src/app/database.py`), exactly as before.
- **Changes to tables that already exist in deployed databases** are handled by
  versioned [Alembic](https://alembic.sqlalchemy.org) migrations in
  `src/app/migrations/versions/`.

## How the startup runner works

`run_db_migrations()` in `src/app/db_migrations.py` runs on every boot, after
`create_tables()`:

1. If the `saved_prompt` table is absent, nothing is migrated (a database that
   `create_all` has not populated is not ours to alter).
2. If the database has no `alembic_version` table (it predates Alembic
   adoption), it is stamped at the baseline revision `0001` — the schema state
   `create_all` produced before Alembic was introduced.
3. `alembic upgrade head` brings the database to the newest revision.
4. The NULL-position heal re-runs on every boot: old-code pods serving during a
   rolling update insert `saved_prompt` rows with no position, and the heal
   appends them after the user's current maximum. This is operational repair,
   not schema migration, so it lives outside Alembic (which runs each revision
   exactly once).

Every step is idempotent and tolerant of concurrent replicas booting
simultaneously: a worker that loses the stamp race or the duplicate-column
ALTER race continues instead of crashing startup.

## Adding a migration

From the repository root (uses `alembic.ini` and a local development database):

```bash
# Autogenerate a revision by diffing the models against the dev database:
uv run alembic revision --autogenerate -m "describe the change"

# Or write one by hand in src/app/migrations/versions/.
# Apply / revert locally:
uv run alembic upgrade head
uv run alembic downgrade -1
```

Rules for revision scripts:

- **Revision ids are readable ordinals** (`0001`, `0002`, …) in migration
  order; `down_revision` chains them.
- **Every revision needs a working `downgrade()`** — that is a large part of
  why Alembic was adopted. Downgrades must restore the prior schema.
- **Revision scripts are self-contained**: no application imports. Revisions
  are frozen history and must not depend on modules that evolve after the
  revision is written. Copy helper logic (SQL, error matching) into the
  revision instead of importing it.
- **Tolerate the `create_all` schema state**: fresh installs already have the
  current models' columns, so an ALTER must be guarded by an inspector check
  (see revision `0002`).
- **Migration SQL must work on both SQLite and PostgreSQL** — use the
  dialect-agnostic SQLAlchemy inspector for detection, and avoid dialect-
  specific syntax such as `UPDATE ... FROM`.
- **SQLite ≥ 3.35** is required for `DROP COLUMN` in downgrade paths.

## Downgrading a production database

The service itself only ever upgrades to head. To step a database back, point
the CLI at the target database by setting `sqlalchemy.url` in `alembic.ini`
(it defaults to a local development SQLite file), then:

```bash
uv run alembic downgrade -1
```

Note that a rolled-back service version runs its old ORM against the new
schema: old code ignores extra columns, so rolling the *service* back does not
require downgrading the database — only do that when you need the schema
itself restored.
