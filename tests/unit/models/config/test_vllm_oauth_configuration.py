"""Unit tests for the vLLM provider oauth configuration block."""

from typing import Any

import pytest
from pydantic import ValidationError

import constants
from models.config import VllmInferenceProviderConfig


def minimal_oauth_block() -> dict[str, Any]:
    """Return the smallest valid oauth configuration block."""
    return {
        "token_url": "https://idp.example.com/token",
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
    }


def test_minimal_oauth_block_parses_with_defaults() -> None:
    """A minimal oauth block validates and gets the documented defaults."""
    config = VllmInferenceProviderConfig.model_validate(
        {"oauth": minimal_oauth_block()}
    )
    assert config.oauth is not None
    assert str(config.oauth.token_url) == "https://idp.example.com/token"
    assert config.oauth.client_id.get_secret_value() == "test-client-id"
    assert config.oauth.client_secret.get_secret_value() == "test-client-secret"
    assert config.oauth.scope is None
    assert config.oauth.audience is None
    assert config.oauth.resource is None
    assert config.oauth.grant_type == constants.DEFAULT_OAUTH_GRANT_TYPE
    assert config.oauth.client_auth_method == constants.DEFAULT_OAUTH_CLIENT_AUTH_METHOD


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        (
            "grant_type",
            "authorization_code",
            r"Unsupported grant_type 'authorization_code'\. Supported: ",
        ),
        (
            "client_auth_method",
            "in_header",
            r"Unsupported client_auth_method 'in_header'\. Supported: ",
        ),
    ],
)
def test_unsupported_grant_type_and_client_auth_method_fail(
    field: str, value: str, message: str
) -> None:
    """grant_type and client_auth_method reject unsupported values."""
    oauth_block = minimal_oauth_block()
    oauth_block[field] = value
    with pytest.raises(ValidationError, match=message):
        VllmInferenceProviderConfig.model_validate({"oauth": oauth_block})


def test_token_url_with_credentials_is_rejected() -> None:
    """A token URL with embedded credentials is rejected.

    httpx2 would send the URL userinfo as a Basic header, overriding the
    configured client authentication. The error message names neither the
    URL nor the password.
    """
    oauth_block = minimal_oauth_block()
    oauth_block["token_url"] = "https://user:secret-password@idp.example.com/token"
    with pytest.raises(
        ValidationError, match="token_url must not contain credentials"
    ) as exc_info:
        VllmInferenceProviderConfig.model_validate({"oauth": oauth_block})

    assert "secret-password" not in str(exc_info.value)


def test_oauth_and_api_key_are_mutually_exclusive() -> None:
    """Setting both oauth and api_key fails with an actionable message."""
    with pytest.raises(
        ValidationError,
        match=r"'oauth' and 'api_key' are mutually exclusive; set only one",
    ):
        VllmInferenceProviderConfig.model_validate(
            {"api_key": "some-key", "oauth": minimal_oauth_block()}
        )
