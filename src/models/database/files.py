"""Persistence model for uploaded file bytes."""

from sqlalchemy import Integer, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from models.database.base import Base


class UploadedFile(Base):  # pylint: disable=too-few-public-methods
    """One uploaded file stored in the service database.

    Vector indexes stay in ``rag.dynamic``. This row holds the original
    bytes until they are attached, and after that when the service is
    configured to keep them.
    """

    __tablename__ = "uploaded_file"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)

    filename: Mapped[str] = mapped_column(String(512))

    content: Mapped[bytes] = mapped_column(LargeBinary())

    byte_count: Mapped[int] = mapped_column(Integer())

    created_at: Mapped[int] = mapped_column(Integer())

    purpose: Mapped[str] = mapped_column(String(64), default="assistants")
