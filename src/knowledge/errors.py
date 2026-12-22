"""Exceptions raised by the knowledge source registry."""


class KnowledgeError(Exception):
    """Base class for knowledge errors translated at the HTTP boundary."""


class DuplicateKnowledgeSourceError(Exception):
    """Raised when a knowledge source name is already registered."""

    def __init__(self, name: str) -> None:
        """Initialize with the name that was already registered.

        Args:
            name: Knowledge source name that collided.

        """
        super().__init__(f"Knowledge source {name!r} is already registered")
        self.name = name


class KnowledgeSourceNotFoundError(KnowledgeError):
    """Raised when no knowledge source is registered for the requested name."""

    def __init__(self, name: str) -> None:
        """Initialize with the unknown source name.

        Args:
            name: Knowledge source name from configuration.

        """
        super().__init__(f"Knowledge source {name!r} is not registered")
        self.name = name


class DynamicStoreExistsError(Exception):
    """Raised when a runtime vector store name is already in the database."""

    def __init__(self, name: str) -> None:
        """Initialize with the store name that collided.

        Args:
            name: Public source name, ``dynamic-<store name>``.

        """
        super().__init__(f"Vector store {name!r} already exists")
        self.name = name


class DynamicStoreNotFoundError(Exception):
    """Raised when a runtime vector store is not in the configured database."""

    def __init__(self, name: str) -> None:
        """Initialize with the missing store name.

        Args:
            name: Public source name, ``dynamic-<store name>``.

        """
        super().__init__(f"Vector store {name!r} was not found")
        self.name = name


class VectorStoreReadOnlyError(Exception):
    """Raised when a vector store does not accept document writes."""

    def __init__(self, store: str) -> None:
        """Initialize with the store that refused the write.

        Args:
            store: Store type or id that is read-only.

        """
        super().__init__(f"{store} does not accept document writes")
        self.store = store
