"""SQLite connection handler."""

import sqlite3
from pathlib import Path
from typing import Any

from log import get_logger
from models.config import SQLiteDatabaseConfiguration

logger = get_logger(__name__)


class QuotaStorageError(Exception):
    """The quota database cannot be opened at the configured path."""


def connect_sqlite(config: SQLiteDatabaseConfiguration) -> Any:
    """
    Create and return a SQLite database connection using the provided configuration.

    The parent directory of `db_path` is created when it does not exist, as
    the SQLite conversation cache does: a quota database in a directory that
    is not there yet works after a restart with that configuration, instead
    of failing with "unable to open database file" (LCORE-5501).

    Parameters:
    ----------
        config (SQLiteDatabaseConfiguration): Configuration containing the
        `db_path` used to open the SQLite database.

    Returns:
    -------
        sqlite3.Connection: The open SQLite connection with autocommit enabled.

    Raises:
    ------
        QuotaStorageError: If the parent directory of `db_path` cannot be
            created; the message names the path.
        sqlite3.Error: If establishing the connection fails.

    """
    logger.info("Connecting to SQLite storage")
    try:
        Path(config.db_path).parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        logger.exception("Error creating the quota database directory:\n%s", e)
        raise QuotaStorageError(
            f"Cannot create directory for quota database {config.db_path}: {e}"
        ) from e
    # make sure the connection will have known state
    # even if SQLite is not alive
    connection = None
    try:
        connection = sqlite3.connect(database=config.db_path)
        if connection is not None:
            connection.autocommit = True
        return connection
    except sqlite3.Error as e:
        logger.exception("Error initializing SQLite cache:\n%s", e)
        raise
