"""Exceptions raised by uploaded-file storage."""


class StoredFileNotFoundError(Exception):
    """Raised when an uploaded file id is not in the service database."""

    def __init__(self, file_id: str) -> None:
        """Initialize with the missing file id.

        Args:
            file_id: File id from the upload response.

        """
        super().__init__(f"File {file_id!r} was not found")
        self.file_id = file_id
