"""Domain exceptions for the prompts module."""


class PromptError(Exception):
    """Base class for prompt domain errors translated at the HTTP boundary."""


class PromptValidationError(PromptError):
    """Invalid prompt field values."""

    def __init__(self, reason: str) -> None:
        """Store the validation failure reason."""
        self.reason = reason
        super().__init__(reason)


class PromptNotFoundError(PromptError):
    """No prompt exists for the given identifier."""

    def __init__(self, prompt_id: str) -> None:
        """Store the missing prompt id."""
        self.prompt_id = prompt_id
        super().__init__(f"Prompt id={prompt_id} not found")


class PromptVersionNotFoundError(PromptError):
    """A prompt version does not exist for the given identifier."""

    def __init__(self, prompt_id: str, version: int) -> None:
        """Store the prompt id and missing version."""
        self.prompt_id = prompt_id
        self.version = version
        super().__init__(f"Version {version} of prompt id={prompt_id} not found")


class InvalidPromptIdError(PromptError):
    """A client-supplied prompt id is not a valid prompt identifier."""

    def __init__(self, prompt_id: str) -> None:
        """Store the rejected id."""
        self.prompt_id = prompt_id
        super().__init__(f"Invalid prompt id: {prompt_id}")


class PromptRenderError(PromptError):
    """Prompt rendering error."""

    def __init__(self, reason: str) -> None:
        """Store the render failure reason."""
        self.reason = reason
        super().__init__(reason)
