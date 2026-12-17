"""Unit tests for SQLite connection handler."""

from pathlib import Path
from sqlite3 import OperationalError

import pytest

from models.config import SQLiteDatabaseConfiguration
from quota.connect_sqlite import QuotaStorageError, connect_sqlite


def test_connect_sqlite_when_connection_established() -> None:
    """Open an in-memory SQLite database for quota storage."""
    configuration = SQLiteDatabaseConfiguration(db_path=":memory:")

    # connection should be established
    connection = connect_sqlite(configuration)
    assert connection is not None


def test_connect_sqlite_when_connection_error() -> None:
    """Surface SQLite connection failures from invalid database paths."""
    configuration = SQLiteDatabaseConfiguration(db_path="/")

    # connection should not be established
    with pytest.raises(OperationalError, match="unable to open database file"):
        _ = connect_sqlite(configuration)


def test_connect_sqlite_creates_the_missing_database_directory(tmp_path: Path) -> None:
    """A database path in a directory that does not exist yet is usable (LCORE-5501)."""
    db_path = tmp_path / "quota" / "store" / "quota.db"
    configuration = SQLiteDatabaseConfiguration(db_path=str(db_path))

    connection = connect_sqlite(configuration)

    assert connection is not None
    assert db_path.parent.is_dir()
    cursor = connection.cursor()
    cursor.execute("SELECT 1")
    assert cursor.fetchone() == (1,)
    connection.close()


def test_connect_sqlite_names_the_path_when_the_directory_cannot_be_created(
    tmp_path: Path,
) -> None:
    """A parent that is a file cannot become a directory; the error names the path."""
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("", encoding="utf-8")
    db_path = blocker / "quota.db"
    configuration = SQLiteDatabaseConfiguration(db_path=str(db_path))

    with pytest.raises(QuotaStorageError, match=str(db_path)):
        connect_sqlite(configuration)
