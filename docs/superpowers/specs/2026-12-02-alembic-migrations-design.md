# Alembic Schema Migrations — Design

**Status:** Approved (2026-12-02)
**Branch:** `lcore-5540-saved-prompts-position-put`
**Replaces:** the hand-rolled `src/app/schema_migrations.py` introduced on this branch, in response to PR review feedback.

## Intent

The reviewer objected that the branch's startup migration for `saved_prompt.position`
is a one-way, hand-rolled detect-then-ALTER with no downgrade path and no framework
for future schema changes. This design replaces it with Alembic while keeping the
PR's blast radius small.

## Goals

- The `position` column migration becomes a versioned Alembic revision with both
  `upgrade()` and `downgrade()`.
- Future schema changes are new revisions (autogenerate-able against
  `Base.metadata`), not more hand-written blocks in a startup module.
- Existing deployments (tables, no `alembic_version` table) and fresh installs
  (`create_all` output) both converge to head on boot without manual operator steps.
- The rolling-update NULL-position heal keeps running on every boot.

## Non-goals

- **Full Alembic ownership of initial schema creation.** `Base.metadata.create_all`
  stays in the startup path (hybrid approach — Option B). Moving table creation
  into a baseline migration is a possible follow-up ticket.
- Migrating `a2a_storage` (own async `create_all` per store) or `quota/`
  (raw `CREATE TABLE IF NOT EXISTS` SQL) — separate stores, separate work.
- Adding the `uq_saved_prompt_user_position` unique index to existing data (the
  current hand-rolled migration does not create it either; backfilling it safely
  against possibly-duplicate positions is out of scope).

## Key decisions

- **Hybrid (Option B):** `create_all` owns fresh-install table creation; Alembic
  owns alterations to existing tables. Chosen over full ownership (Option A) to
  avoid reworking every table's creation path and the integration/e2e suites that
  assume `create_all`.
- **Baseline stamping rule:** on boot, if `saved_prompt` exists but has no Alembic
  revision, stamp the empty baseline revision `0001` and upgrade to head. The
  `0002` revision guards its `ALTER` with an inspector check, so fresh installs
  (where `create_all` already added `position`) are a no-op for the DDL and only
  run the backfill. No column-detection logic in the runner.
- **Boot-time heal stays outside Alembic:** Alembic runs each revision exactly
  once, but old-code pods during a rolling update keep writing NULL positions.
  A `heal_null_positions(engine)` startup function (same SQL as the revision's
  backfill) covers this; it is operational repair, not schema migration.
- **Migration scripts are self-contained:** revision `0002` carries its own copy
  of the backfill SQL and duplicate-column race tolerance. Revisions are frozen
  history and must not import application modules that evolve.
- **Migrations live inside the package** (`src/app/migrations/`) so they ship with
  the built wheel; the service runs them programmatically at startup (K8s pods
  have no separate migration job). A root `alembic.ini` supports developer CLI
  use (autogenerate) against a dev database URL.

## Constraints

- Both dialects (SQLite, PostgreSQL) must be supported by all migration SQL.
- SQLite ≥ 3.35 required for `DROP COLUMN` in the downgrade path.
- Concurrent replicas booting simultaneously must not crash startup (stamp race
  and duplicate-column race both tolerated).
- Adding `alembic` to `pyproject.toml` requires the full Konflux chain
  (`uv lock`, `scripts/konflux_resolve.py`, `.tekton` package list verification)
  in the same PR.
