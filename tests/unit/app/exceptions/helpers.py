"""Shared helpers for application exception unit tests."""

from fastapi import Request

from conversations.display_history.errors import ConversationHistoryError
from prompts.exceptions import PromptError
from providers.inference.errors import InferenceError

CONVERSATION_ID = "123e4567-e89b-12d3-a456-426614174000"
USER_ID = "mock_user_id"
RESPONSE_ID = "resp_abc123"
PROMPT_ID = "pmpt_0123456789abcdef0123456789abcdef01234567"


class UnmappedConversationHistoryError(ConversationHistoryError):
    """Test-only domain error with no HTTP mapping."""

    def __init__(self, message: str = "secret-internal-detail") -> None:
        """Initialize with a message used to verify sanitization in handler tests."""
        super().__init__(message)


class UnmappedInferenceError(InferenceError):
    """Test-only inference domain error with no HTTP mapping."""

    def __init__(self, message: str = "secret-internal-detail") -> None:
        """Initialize with a message used to verify sanitization in handler tests."""
        super().__init__(message)


class UnmappedPromptError(PromptError):
    """Test-only prompt domain error with no HTTP mapping."""

    def __init__(self, message: str = "secret-internal-detail") -> None:
        """Initialize with a message used to verify sanitization in handler tests."""
        super().__init__(message)


def http_request(method: str = "GET") -> Request:
    """Build a minimal HTTP request with the given method."""
    return Request(scope={"type": "http", "method": method})
