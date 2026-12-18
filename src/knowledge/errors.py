"""Exceptions raised by the knowledge source registry."""


class KnowledgeError(Exception):
    """Base class for knowledge errors translated at the HTTP boundary."""


class DuplicateKnowledgeSourceError(KnowledgeError):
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


class KnowledgeSourceNotDynamicError(KnowledgeError):
    """Raised when register or unregister is used on a static knowledge source."""

    def __init__(self, name: str) -> None:
        """Initialize with the static source name.

        Args:
            name: Knowledge source name that is not dynamic.

        """
        super().__init__(f"Knowledge source {name!r} is not dynamic")
        self.name = name


class VectorStoreReadOnlyError(KnowledgeError):
    """Raised when a vector store does not accept document writes."""

    def __init__(self, store: str) -> None:
        """Initialize with the store that refused the write.

        Args:
            store: Store type or id that is read-only.

        """
        super().__init__(f"{store} does not accept document writes")
        self.store = store
