# Alembic Schema Migrations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the hand-rolled startup schema migration on this branch with versioned, reversible Alembic migrations, keeping `create_all` for fresh installs (hybrid approach).

**Architecture:** A new `src/app/migrations/` Alembic script directory ships inside the package; a thin runner (`src/app/db_migrations.py`) stamps the baseline revision on first boot of an existing deployment, upgrades to head, and re-runs the NULL-position heal on every boot. `src/app/schema_migrations.py` is deleted; `src/app/main.py` calls the new runner.

**Tech Stack:** Alembic (`alembic>=1.13`) on the existing SQLAlchemy 2.0 sync engine (SQLite + PostgreSQL).

**Spec:** `docs/superpowers/specs/2026-12-02-alembic-migrations-design.md`

## Global Constraints

- All commands run through `uv run` (per CLAUDE.md).
- Commit messages start with `LCORE-5540: ` and end with the Co-Authored-By line.
- Everything under `src/` is linted (pylint `source-roots = "src"`, ruff, pyright, pydocstyle, black): every module, class, and function needs a docstring; full type annotations.
- Tests use pytest (never unittest); async tests use `pytest.mark.asyncio`.
- Migration SQL must work on both SQLite and PostgreSQL (dialect-agnostic inspector checks; no `UPDATE ... FROM`).
- If `uv lock` cannot run due to sandbox network restrictions, do NOT commit the `pyproject.toml` change — flag it as a follow-up requiring manual lockfile regeneration (CLAUDE.md rule) and stop to discuss.
- Before declaring done: `uv run make format`, `uv run make verify`, `uv run make test-unit` all pass.
- Revisions use readable ids: `0001` (baseline), `0002` (add position).

## Review Focus

- **Fresh install where `create_all` already added `position`**: `0002`'s ALTER must be skipped (inspector guard), not crash with duplicate-column — pinned in Task 2.
- **Concurrent replica races** (both stamp and ALTER): the losing replica must continue, not crash startup — pinned in Tasks 2 and 3.
- **Existing deployment with no `alembic_version` table**: gets stamped at `0001` and migrated exactly once; a second boot changes nothing — pinned in Task 3.
- **Rolling-update NULL heal still runs once the DB is at head**: rows written by old-code pods get positions on a later boot — pinned in Task 3.
- **Downgrade actually restores the prior schema**: `position` gone, other columns/data intact — pinned in Task 2.

---

### Task 1: Alembic dependency, migrations package, baseline revision

**Files:**
- Modify: `pyproject.toml` (dependencies list, next to `sqlalchemy[asyncio]>=2.0.42`)
- Create: `src/app/migrations/__init__.py`
- Create: `src/app/migrations/env.py`
- Create: `src/app/migrations/script.py.mako`
- Create: `src/app/migrations/versions/0001_baseline.py`
- Create: `alembic.ini` (repo root)
- Create: `src/app/db_migrations.py`
- Test: `tests/unit/app/test_db_migrations.py`

**Interfaces:**
- Produces: `_build_alembic_config(engine: Engine) -> alembic.config.Config` in `src/app/db_migrations.py` — sets `script_location` to `src/app/migrations` and puts the engine in `config.attributes["engine"]`. Tasks 2 and 3 run migrations through this.

- [ ] **Step 1: Add the dependency and verify it resolves**

Add `"alembic>=1.13",` to the project dependencies in `pyproject.toml`. Run `uv lock` then `uv sync --group dev --group ogxlibdev`. If `uv lock` fails from network restrictions, stop and apply the CLAUDE.md fallback (drop the `pyproject.toml` change, report) — do not continue.

- [ ] **Step 2: Write the failing scaffolding test**

Create `tests/unit/app/test_db_migrations.py`:

```python
"""Unit tests for Alembic-based database migrations."""

from collections.abc import Generator

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.pool import StaticPool

from app.db_migrations import _build_alembic_config


@pytest.fixture(name="engine")
def engine_fixture() -> Generator[Engine, None, None]:
    """Provide an in-memory SQLite engine with StaticPool for inspection."""
    new_engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    yield new_engine
    new_engine.dispose()


def _current_revision(engine: Engine) -> str | None:
    """Read the single row of the alembic_version table."""
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one_or_none()


def test_upgrade_creates_version_table_at_baseline(engine: Engine) -> None:
    """Upgrading an empty database stamps revision 0001 and creates the table."""
    command.upgrade(_build_alembic_config(engine), "head")

    assert "alembic_version" in inspect(engine).get_table_names()
    assert _current_revision(engine) == "0001"
```

- [ ] **Step 3: Run test to verify it fails**

Run: `uv run pytest tests/unit/app/test_db_migrations.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.db_migrations'`

- [ ] **Step 4: Implement the scaffolding**

`src/app/db_migrations.py` — module docstring explaining the hybrid scheme, then:

```python
_MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def _build_alembic_config(engine: Engine) -> Config:
    """Build an Alembic Config bound to the given engine programmatically."""
```

Body: `config = Config()`, `config.set_main_option("script_location", str(_MIGRATIONS_DIR))`, `config.attributes["engine"] = engine`, return it.

`src/app/migrations/__init__.py` — package docstring only.

`src/app/migrations/env.py` — online-mode only. Use the engine from `context.config.attributes["engine"]` when present (service/tests); otherwise fall back to `create_engine(context.config.get_main_option("sqlalchemy.url"))` (developer CLI). Configure with `target_metadata = Base.metadata` (import from `models.database.base`) inside `engine.connect()`, `context.begin_transaction()`, `context.run_migrations()`. Raise `NotImplementedError` in offline mode with a docstring explaining why (we only run online).

`src/app/migrations/script.py.mako` — the standard Alembic template (`revision`, `down_revision`, `branch_labels`, `depends_on`, `upgrade()`, `downgrade()`), with a module docstring line so generated files pass pydocstyle.

`src/app/migrations/versions/0001_baseline.py`:

```python
"""Baseline revision: schema owned by Base.metadata.create_all before Alembic adoption."""

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """No-op: the baseline schema is created by Base.metadata.create_all."""


def downgrade() -> None:
    """No-op: the baseline schema is managed by create_all, not by Alembic."""
```

`alembic.ini` (repo root): `[alembic]` section with `script_location = src/app/migrations` and a commented `sqlalchemy.url = sqlite:///./lightspeed-stack.db` for dev CLI use.

- [ ] **Step 5: Run test to verify it passes**

Run: `uv run pytest tests/unit/app/test_db_migrations.py -v`
Expected: PASS

- [ ] **Step 6: Lint and commit**

Run: `uv run make format && uv run make verify`
Commit `pyproject.toml`, `uv.lock`, `alembic.ini`, `src/app/db_migrations.py`, `src/app/migrations/`, `tests/unit/app/test_db_migrations.py`:
`LCORE-5540: add Alembic scaffolding and baseline revision`

---

### Task 2: Revision 0002 — add position column with backfill and downgrade

**Files:**
- Create: `src/app/migrations/versions/0002_add_position_to_saved_prompt.py`
- Test: `tests/unit/app/test_db_migrations.py` (extend)

**Interfaces:**
- Consumes: `_build_alembic_config` from Task 1.
- Produces: revision `0002` (head). Its upgrade adds `saved_prompt.position` (guarded), backfills NULLs newest-first per user (ties by id), tolerates the duplicate-column race; downgrade drops the column.

- [ ] **Step 1: Write the failing migration tests**

Extend `tests/unit/app/test_db_migrations.py`. Reuse the old-schema SQL, `_insert_old_row`, `_positions_by_id`, `_has_position_column` helpers verbatim from `tests/unit/app/test_schema_migrations.py:17-141` (they will be deleted from that file in Task 3). Add a helper that stamps baseline then upgrades:

```python
def _migrate(engine: Engine) -> None:
    """Stamp baseline and upgrade to head, as the runner will."""
    config = _build_alembic_config(engine)
    command.stamp(config, "0001")
    command.upgrade(config, "head")
```

Tests (port the assertions from `test_schema_migrations.py`, now against the revision):

```python
def test_upgrade_adds_position_column_to_old_table(old_schema_engine: Engine) -> None:
    """Old-table upgrade adds position and leaves no NULL values."""

def test_backfill_assigns_positions_newest_first_per_user(old_schema_engine: Engine) -> None:
    """Backfill gives each user 1..N ordered by created_at descending."""
    # assert positions["newest"] == 1, ["middle"] == 2, ["oldest"] == 3
    # assert positions["other-new"] == 1, ["other-old"] == 2

def test_backfill_breaks_created_at_ties_by_id(old_schema_engine: Engine) -> None:
    """Rows with equal created_at are ordered by id ascending."""

def test_empty_old_table_gets_column(old_schema_engine: Engine) -> None:
    """An empty old table gets the column without any row changes."""

def test_upgrade_skips_alter_when_column_already_present(modern_schema_engine: Engine) -> None:
    """Fresh installs (create_all made position) must not re-run the ALTER."""
    # seed one row with position=7 via raw SQL, run _migrate, assert position still 7

def test_downgrade_drops_position_column(old_schema_engine: Engine) -> None:
    """Downgrading 0002 restores the pre-position schema."""
    _migrate(old_schema_engine)
    command.downgrade(_build_alembic_config(old_schema_engine), "0001")
    # assert not _has_position_column(...)
    # assert remaining columns and row count unchanged
```

Port the `old_schema_engine` / `modern_schema_engine` fixtures from `test_schema_migrations.py:29-75`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/unit/app/test_db_migrations.py -v`
Expected: FAIL — revision `0002` not found (`alembic.util.exc.CommandError: No such revision`)

- [ ] **Step 3: Implement revision 0002**

`src/app/migrations/versions/0002_add_position_to_saved_prompt.py` — `revision = "0002"`, `down_revision = "0001"`. `upgrade()`:

1. `bind = op.get_bind()`; skip the ALTER only when `"position"` is already in `inspect(bind).get_columns("saved_prompt")` names (fresh-install guard — `create_all` made the column). The backfill is NOT part of the guard: it always runs.
2. `op.add_column("saved_prompt", sa.Column("position", sa.Integer(), nullable=True))` wrapped in `try/except OperationalError` that re-raises unless the message is a duplicate-column error (copy `_is_duplicate_column_error` from `src/app/schema_migrations.py:47-62` — the migration is self-contained by design; the inspector guard shrinks the race window, the error tolerance closes it).
3. `op.execute(text of _BACKFILL_POSITION_SQL)` — copy verbatim from `src/app/schema_migrations.py:25-44`.

`downgrade()`: `op.drop_column("saved_prompt", "position")`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/unit/app/test_db_migrations.py -v`
Expected: PASS (all of Tasks 1+2)

- [ ] **Step 5: Lint and commit**

Run: `uv run make format && uv run make verify`
Commit: `LCORE-5540: add position column migration with downgrade`

---

### Task 3: Startup runner, boot heal, main.py wiring, delete old module

**Files:**
- Modify: `src/app/db_migrations.py`
- Modify: `src/app/main.py:23` (import) and `src/app/main.py:136` (call)
- Modify: `tests/unit/app/test_main_lifespan.py:30` (mock name)
- Modify: `src/models/database/saved_prompts.py:20` (docstring reference to `app/schema_migrations.py`)
- Delete: `src/app/schema_migrations.py`
- Delete: `tests/unit/app/test_schema_migrations.py`
- Test: `tests/unit/app/test_db_migrations.py` (extend)

**Interfaces:**
- Consumes: `_build_alembic_config` (Task 1), revision head `0002` (Task 2), `_heal_null_positions` in `utils/saved_prompts.py:234` (lazy heal, already exists).
- Produces: `run_db_migrations(engine: Engine) -> None` and `heal_null_positions(engine: Engine) -> int` in `src/app/db_migrations.py`. `app.main` imports and calls `run_db_migrations(get_engine())`.

- [ ] **Step 1: Write the failing runner tests**

Add to `tests/unit/app/test_db_migrations.py` (port scenarios from `test_schema_migrations.py` that aren't already covered, now through `run_db_migrations`):

```python
def test_run_migrates_unversioned_old_database(old_schema_engine: Engine) -> None:
    """A pre-Alembic deployment is stamped at baseline and migrated to head."""
    run_db_migrations(old_schema_engine)
    # assert _has_position_column, _current_revision == "0002",
    # no NULL positions, backfill order preserved (reuse newest-first data)

def test_run_is_idempotent(old_schema_engine: Engine) -> None:
    """A second boot changes nothing and does not error."""

def test_run_noop_when_table_missing(engine: Engine) -> None:
    """A database without the saved_prompt table is left untouched (no alembic_version created)."""

def test_run_on_fresh_install_stamps_and_skips_alter(modern_schema_engine: Engine) -> None:
    """create_all output: stamped, ALTER skipped, revision at head."""

def test_run_heals_null_positions_on_modern_table(modern_schema_engine: Engine) -> None:
    """Rows written without a position during a rolling update heal on boot."""
    # port _seed_rows_with_null_positions + expected {"p1": 1, "p2": 2, "p4-null": 3, "p3-null": 4}

def test_lazy_heal_matches_startup_backfill_ordering(modern_schema_engine: Engine, mocker) -> None:
    """The lazy heal (Python) and the boot heal (SQL) assign identical positions."""
    # port from test_schema_migrations.py:276-312, calling run_db_migrations instead

def test_run_tolerates_concurrent_column_add(modern_schema_engine: Engine, mocker) -> None:
    """A duplicate-column ALTER failure (another replica won the race) is tolerated."""
    # port from test_schema_migrations.py:344-382; the inspector patch now targets
    # the inspector used inside revision 0002 (patch sqlalchemy.inspect via the
    # migration module or seed the race by pre-stamping "0001" only)

def test_run_tolerates_concurrent_stamp(old_schema_engine: Engine, mocker) -> None:
    """A stamp that loses the race (row already inserted) is tolerated."""
    # wrap command.stamp (as imported in app.db_migrations) with a side effect that
    # performs the real stamp and then raises IntegrityError, simulating a lost
    # race; assert run_db_migrations still reaches revision "0002"
```

For the concurrent-column-add test: the cleanest port is to patch `sqlalchemy.inspect` as used in `0002_add_position_to_saved_prompt` so `get_columns` hides `position`, forcing the ALTER path against a modern table. (The existing test at `test_schema_migrations.py:344-382` patches `app.schema_migrations.inspect`; the same patch target moves to the migration module.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/unit/app/test_db_migrations.py -v`
Expected: FAIL with `ImportError: cannot import name 'run_db_migrations'`

- [ ] **Step 3: Implement the runner and heal**

In `src/app/db_migrations.py`:

```python
def run_db_migrations(engine: Engine) -> None:
    """Bring the database to the head Alembic revision and heal NULL positions."""
```

Body: (1) if `"saved_prompt"` not in `inspect(engine).get_table_names()` → debug log, return; (2) `config = _build_alembic_config(engine)`; (3) if `_current_revision(engine) is None` → `_stamp_baseline(config, engine)`; (4) `command.upgrade(config, "head")`; (5) `healed = heal_null_positions(engine)`; log migrated/healed counts like `src/app/schema_migrations.py:119-125` does.

```python
def heal_null_positions(engine: Engine) -> int:
    """Backfill NULL saved_prompt.position rows; returns rows healed."""
```

Body: the `_BACKFILL_POSITION_SQL` copy in its own `engine.begin()` block, return `result.rowcount`. (This is a deliberate second copy of the revision's SQL — operational repair runs every boot, outside Alembic; the parity test pins it to the lazy heal.)

```python
def _current_revision(engine: Engine) -> str | None:
    """Read the current Alembic revision, or None when unversioned."""
```

Body: `MigrationContext.configure(connection).get_current_revision()` inside `engine.connect()`.

```python
def _stamp_baseline(config: Config, engine: Engine) -> None:
    """Stamp revision 0001, tolerating a concurrent replica winning the race."""
```

Body: `try: command.stamp(config, "0001")` / `except SQLAlchemyError:` re-check `_current_revision(engine)`; still None → raise, otherwise log and continue.

Then: swap `src/app/main.py` to `from app.db_migrations import run_db_migrations` and `run_db_migrations(get_engine())`; change `"run_startup_migrations"` to `"run_db_migrations"` in the mock list at `tests/unit/app/test_main_lifespan.py:24-32`; update the docstring at `src/models/database/saved_prompts.py:20` to reference `app/db_migrations.py`; `git rm src/app/schema_migrations.py tests/unit/app/test_schema_migrations.py`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/unit/app/test_db_migrations.py tests/unit/app/test_main_lifespan.py tests/unit/utils/test_saved_prompts.py -v`
Expected: PASS

- [ ] **Step 5: Lint and commit**

Run: `uv run make format && uv run make verify`
Commit: `LCORE-5540: run Alembic migrations at startup, keep boot heal, drop hand-rolled module`

---

### Task 4: Konflux chain, developer docs, full CI

**Files:**
- Regenerate: `.konflux/requirements.hashes.wheel.txt`, `.konflux/requirements.hashes.source.txt`, `.konflux/requirements.hashes.wheel.pypi.txt`, `.konflux/requirements-build.txt`
- Verify: `.tekton/lightspeed-stack-0-8-pull-request.yaml`, `.tekton/lightspeed-stack-0-8-push.yaml`
- Create: `docs/devel_doc/schema_migrations.md`

- [ ] **Step 1: Regenerate Konflux requirement files**

Run: `python3 scripts/konflux_resolve.py --profile cpu`
Requires podman + network. If it fails in the sandbox, note it in the PR body as a required follow-up (same rule as `uv lock`) — do not fake the files.

- [ ] **Step 2: Verify the Tekton package lists include alembic**

Confirm `alembic` (and `mako` if not already present) appear in the `"packages"` lists of both `.tekton` files listed in `.konflux/profiles.toml`.

- [ ] **Step 3: Write the developer doc**

`docs/devel_doc/schema_migrations.md`, short page: hybrid scheme (create_all + Alembic), how the boot runner stamps/upgrades/heals, how to add a migration (`uv run alembic revision --autogenerate -m "..."` with `alembic.ini`, or hand-write against `src/app/migrations/versions/`), downgrade note (SQLite ≥ 3.35), and the self-containment rule for revision scripts.

- [ ] **Step 4: Full CI gate**

Run: `uv run make format && uv run make verify && uv run make test-unit`
Expected: all pass. Also `grep -rn "schema_migrations" src/ tests/` → no hits.

- [ ] **Step 5: Commit**

Commit: `LCORE-5540: regenerate Konflux requirements and document migration workflow`
