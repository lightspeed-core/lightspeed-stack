"""Unit tests for the vLLM provider oauth configuration block."""

from typing import Any

import pytest
from pydantic import ValidationError

import constants
from configuration import replace_env_vars_preserving_native_override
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


def test_basic_auth_client_auth_method_is_accepted() -> None:
    """client_auth_method 'basic_auth' is a supported value."""
    oauth_block = minimal_oauth_block()
    oauth_block["client_auth_method"] = constants.OAUTH_CLIENT_AUTH_BASIC_AUTH
    config = VllmInferenceProviderConfig.model_validate({"oauth": oauth_block})
    assert config.oauth is not None
    assert config.oauth.client_auth_method == constants.OAUTH_CLIENT_AUTH_BASIC_AUTH


def test_optional_oauth_fields_accept_any_strings() -> None:
    """scope, audience, and resource are optional plain strings.

    resource also accepts an application GUID (Microsoft Entra ID v1).
    """
    oauth_block = minimal_oauth_block()
    oauth_block["scope"] = "inference read:models"
    oauth_block["audience"] = "https://vllm.example.com"
    oauth_block["resource"] = "00000000-1111-2222-3333-444444444444"
    config = VllmInferenceProviderConfig.model_validate({"oauth": oauth_block})
    assert config.oauth is not None
    assert config.oauth.scope == "inference read:models"
    assert config.oauth.audience == "https://vllm.example.com"
    assert config.oauth.resource == "00000000-1111-2222-3333-444444444444"


def test_oauth_and_api_key_are_mutually_exclusive() -> None:
    """Setting both oauth and api_key fails with an actionable message."""
    with pytest.raises(
        ValidationError,
        match=r"'oauth' and 'api_key' are mutually exclusive; set only one",
    ):
        VllmInferenceProviderConfig.model_validate(
            {"api_key": "some-key", "oauth": minimal_oauth_block()}
        )


def test_api_key_without_oauth_still_accepted() -> None:
    """An api_key alone keeps working (no oauth block)."""
    config = VllmInferenceProviderConfig.model_validate({"api_key": "some-key"})
    assert config.oauth is None
    assert config.api_key is not None
    assert config.api_key.get_secret_value() == "some-key"


def test_env_substitution_resolves_nested_oauth_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """${env.*} references inside oauth resolve through the config loader.

    Parameters:
        monkeypatch: Fixture that sets and restores environment variables.

    """
    monkeypatch.setenv("LCORE_TEST_OAUTH_CLIENT_ID", "env-client-id")
    monkeypatch.setenv("LCORE_TEST_OAUTH_CLIENT_SECRET", "env-client-secret")
    monkeypatch.setenv("LCORE_TEST_OAUTH_SCOPE", "inference")
    resolved = replace_env_vars_preserving_native_override(
        {
            "oauth": {
                "token_url": "https://idp.example.com/token",
                "client_id": "${env.LCORE_TEST_OAUTH_CLIENT_ID}",
                "client_secret": "${env.LCORE_TEST_OAUTH_CLIENT_SECRET}",
                "scope": "${env.LCORE_TEST_OAUTH_SCOPE}",
            }
        }
    )

    config = VllmInferenceProviderConfig.model_validate(resolved)
    assert config.oauth is not None
    assert config.oauth.client_id.get_secret_value() == "env-client-id"
    assert config.oauth.client_secret.get_secret_value() == "env-client-secret"
    assert config.oauth.scope == "inference"
