"""Store operations for uploaded files in the service database."""

import time
from dataclasses import dataclass
from uuid import uuid4

from app.database import get_session
from files.exceptions import StoredFileNotFoundError
from log import get_logger
from models.database.files import UploadedFile

logger = get_logger(__name__)


@dataclass(frozen=True)
class StoredFile:
    """File bytes copied out of the database session."""

    id: str
    filename: str
    content: bytes
    byte_count: int
    created_at: int
    purpose: str


def save_file(
    filename: str, content: bytes, *, purpose: str = "assistants"
) -> StoredFile:
    """Insert one uploaded file and return its stored fields.

    Args:
        filename: Name reported by the upload.
        content: Raw file bytes.
        purpose: File purpose stored with the row. Defaults to ``assistants``.

    Returns:
        The stored file, including its generated id.

    """
    stored = StoredFile(
        id=f"file-{uuid4()}",
        filename=filename,
        content=content,
        byte_count=len(content),
        created_at=int(time.time()),
        purpose=purpose,
    )
    with get_session() as session:
        session.add(
            UploadedFile(
                id=stored.id,
                filename=stored.filename,
                content=stored.content,
                byte_count=stored.byte_count,
                created_at=stored.created_at,
                purpose=stored.purpose,
            )
        )
        session.commit()
    logger.debug("Stored uploaded file id=%s", stored.id)
    return stored


def load_file(file_id: str) -> StoredFile:
    """Return one uploaded file.

    Args:
        file_id: File id returned by :func:`save_file`.

    Returns:
        The stored file.

    Raises:
        StoredFileNotFoundError: No row has that id.

    """
    with get_session() as session:
        row = session.get(UploadedFile, file_id)
        if row is None:
            raise StoredFileNotFoundError(file_id)
        return StoredFile(
            id=row.id,
            filename=row.filename,
            content=bytes(row.content),
            byte_count=row.byte_count,
            created_at=row.created_at,
            purpose=row.purpose,
        )


def remove_file(file_id: str) -> bool:
    """Delete one uploaded file.

    Args:
        file_id: File id returned by :func:`save_file`.

    Returns:
        True when a row was deleted.

    """
    with get_session() as session:
        row = session.get(UploadedFile, file_id)
        if row is None:
            return False
        session.delete(row)
        session.commit()
    logger.debug("Deleted uploaded file id=%s", file_id)
    return True
