"""Unit tests for the redaction of secret-looking values in ``native_override``.

``ogx.config.native_override`` is raw OGX schema; an operator may have put a
literal API key or password in it (a migrated two-file configuration lifts
the whole run.yaml). The model keeps the values for synthesis but shows them
redacted wherever it is serialized or printed: the startup log, ``/v1/config``
and ``--dump-configuration``.
"""

from typing import Any, cast

from models.config import (
    REDACTED_VALUE,
    OgxConfiguration,
    UnifiedOgxConfig,
    redact_secrets,
)

OVERRIDE: dict[str, Any] = {
    "providers": {
        "inference": [
            {
                "provider_id": "openai",
                "provider_type": "remote::openai",
                "config": {"api_key": "sk-literal", "base_url": "https://api.example"},
            },
            {
                "provider_id": "vllm",
                "provider_type": "remote::vllm",
                "config": {"api_token": "${env.VLLM_API_KEY}", "url": "http://vllm"},
            },
        ]
    },
    "storage": {
        "backends": {
            "kv_default": {
                "type": "kv_postgres",
                "host": "db",
                "port": 5432,
                "password": "hunter2",
                "user": "lcs",
            }
        }
    },
    "credentials": {"user": "svc", "nested": ["a", "b"]},
    "models": [{"model_id": "gpt-4o-mini", "provider_id": "openai"}],
}


def test_redact_secrets_hides_literal_values_under_secret_keys() -> None:
    """Literal strings under api_key, password and the like are replaced."""
    redacted = redact_secrets(OVERRIDE)
    assert isinstance(redacted, dict)
    openai = redacted["providers"]["inference"][0]["config"]
    assert openai["api_key"] == REDACTED_VALUE
    assert openai["base_url"] == "https://api.example"
    assert redacted["storage"]["backends"]["kv_default"]["password"] == REDACTED_VALUE
    assert redacted["storage"]["backends"]["kv_default"]["port"] == 5432
    assert redacted["storage"]["backends"]["kv_default"]["user"] == "lcs"


def test_redact_secrets_keeps_env_references_and_other_values() -> None:
    """A ${env.*} reference names a variable and stays; unrelated values stay."""
    redacted = redact_secrets(OVERRIDE)
    assert isinstance(redacted, dict)
    vllm = redacted["providers"]["inference"][1]["config"]
    assert vllm["api_token"] == "${env.VLLM_API_KEY}"
    assert vllm["url"] == "http://vllm"
    assert redacted["models"] == OVERRIDE["models"]


def test_redact_secrets_masks_a_literal_default_but_keeps_the_variable() -> None:
    """``${env.VAR}`` stays; ``${env.VAR:=literal}`` keeps the name and hides the default."""
    override = {
        "api_key": "${env.API_KEY}",
        "api_token": "${env.API_KEY:=example-literal}",
        "password": "${env.DB_PASSWORD:=}",
        "secret": "${env.SECRET:+set}",
    }
    assert redact_secrets(override) == {
        "api_key": "${env.API_KEY}",
        "api_token": "${env.API_KEY:=" + REDACTED_VALUE + "}",
        "password": "${env.DB_PASSWORD:=}",
        "secret": "${env.SECRET:+" + REDACTED_VALUE + "}",
    }


def test_redact_secrets_matches_markers_in_any_key_shape_except_known_settings() -> (
    None
):
    """Every key shape with a marker is a secret; only the listed count settings are not."""
    override = {
        "max_tokens": "${env.MAX_TOKENS:=4096}",
        "MAX_TOKENS": "4096",
        "max_context_tokens": "8192",
        "default_chunk_size_tokens": "512",
        "tokens_per_minute": "100",
        "tokensPerMinute": "100",
        "tokenizer": "gpt2",
        "tokenizer_encoding": "cl100k_base",
        "model_tokenizer_mappings": "{}",
        "hftoken": "literal",
        "HFTOKEN": "literal",
        "accesstoken": "literal",
        "oauth_tokens": "literal",
        "aws_session_token": "literal",
        "bearer": "literal",
        "db_pwd": "literal",
        "clientsecret": "literal",
        "dbpassword": "literal",
        "apitoken": "literal",
        "tokens": "literal",
        "passwords": "literal",
        "api_keys": "literal",
        "secretkey": "literal",
        "AWS_SECRETACCESSKEY": "literal",
        "bearertoken": "literal",
        "githubtoken": "literal",
        "authtoken": "literal",
        "refreshtoken": "literal",
        "sharedsecret": "literal",
        "x_api_key_2": "literal",
        "ACCESSKEY": "literal",
        "PRIVATEKEY": "literal",
        "OpenAIToken": "literal",
        "HFToken": "literal",
        "apikey": "literal",
        "apiKey": "literal",
        "accessToken": "literal",
        "api-key": "literal",
        "db.password": "literal",
        "passphrase": "literal",
        "aws_secret_access_key": "literal",
        "client-secret": "literal",
    }
    assert redact_secrets(override) == {
        "max_tokens": "${env.MAX_TOKENS:=4096}",
        "MAX_TOKENS": "4096",
        "max_context_tokens": "8192",
        "default_chunk_size_tokens": "512",
        "tokens_per_minute": "100",
        "tokensPerMinute": "100",
        "tokenizer": "gpt2",
        "tokenizer_encoding": "cl100k_base",
        "model_tokenizer_mappings": "{}",
        "hftoken": REDACTED_VALUE,
        "HFTOKEN": REDACTED_VALUE,
        "accesstoken": REDACTED_VALUE,
        "oauth_tokens": REDACTED_VALUE,
        "aws_session_token": REDACTED_VALUE,
        "bearer": REDACTED_VALUE,
        "db_pwd": REDACTED_VALUE,
        "clientsecret": REDACTED_VALUE,
        "dbpassword": REDACTED_VALUE,
        "apitoken": REDACTED_VALUE,
        "tokens": REDACTED_VALUE,
        "passwords": REDACTED_VALUE,
        "api_keys": REDACTED_VALUE,
        "secretkey": REDACTED_VALUE,
        "AWS_SECRETACCESSKEY": REDACTED_VALUE,
        "bearertoken": REDACTED_VALUE,
        "githubtoken": REDACTED_VALUE,
        "authtoken": REDACTED_VALUE,
        "refreshtoken": REDACTED_VALUE,
        "sharedsecret": REDACTED_VALUE,
        "x_api_key_2": REDACTED_VALUE,
        "ACCESSKEY": REDACTED_VALUE,
        "PRIVATEKEY": REDACTED_VALUE,
        "OpenAIToken": REDACTED_VALUE,
        "HFToken": REDACTED_VALUE,
        "apikey": REDACTED_VALUE,
        "apiKey": REDACTED_VALUE,
        "accessToken": REDACTED_VALUE,
        "api-key": REDACTED_VALUE,
        "db.password": REDACTED_VALUE,
        "passphrase": REDACTED_VALUE,
        "aws_secret_access_key": REDACTED_VALUE,
        "client-secret": REDACTED_VALUE,
    }


def test_redact_secrets_masks_headers_url_credentials_and_numeric_secrets() -> None:
    """Header values, URL user-info and unquoted numbers are secrets; paths are not."""
    override = {
        "network": {
            "headers": {"Cookie": "c=1", "X-Trace-Id": "abc"},
            "proxy": {
                "https": "http://u:pw@proxy:3128",
                "http": "http://${env.PROXY_USER}:${env.PROXY_PW}@proxy:3128",
            },
        },
        "base_url": "https://api.example/v1",
        "api_key": 12345,
        "password": True,
        "aws_web_identity_token_file": "/var/run/secrets/token",
        "private_key_path": "/etc/tls/key.pem",
    }
    assert redact_secrets(override) == {
        "network": {
            "headers": {"Cookie": REDACTED_VALUE, "X-Trace-Id": REDACTED_VALUE},
            "proxy": {
                "https": "http://" + REDACTED_VALUE + "@proxy:3128",
                "http": "http://${env.PROXY_USER}:${env.PROXY_PW}@proxy:3128",
            },
        },
        "base_url": "https://api.example/v1",
        "api_key": REDACTED_VALUE,
        "password": REDACTED_VALUE,
        "aws_web_identity_token_file": "/var/run/secrets/token",
        "private_key_path": "/etc/tls/key.pem",
    }


def test_redact_secrets_covers_everything_below_a_secret_key() -> None:
    """Strings anywhere below a key such as credentials are hidden, including in lists."""
    redacted = redact_secrets(OVERRIDE)
    assert isinstance(redacted, dict)
    assert redacted["credentials"] == {
        "user": REDACTED_VALUE,
        "nested": [REDACTED_VALUE, REDACTED_VALUE],
    }


def test_redact_secrets_does_not_modify_the_input() -> None:
    """The original mapping is left as it is."""
    redact_secrets(OVERRIDE)
    assert OVERRIDE["providers"]["inference"][0]["config"]["api_key"] == "sk-literal"
    assert OVERRIDE["storage"]["backends"]["kv_default"]["password"] == "hunter2"


def test_model_keeps_the_values_but_serializes_and_prints_them_redacted() -> None:
    """The model's field holds the literal values; dump, JSON and repr hide them."""
    config = UnifiedOgxConfig.model_validate(
        {"baseline": "empty", "native_override": OVERRIDE}
    )
    held = cast(dict[str, Any], config.native_override)
    assert held["providers"]["inference"][0]["config"]["api_key"] == "sk-literal"
    dumped = config.model_dump()
    assert dumped["native_override"]["providers"]["inference"][0]["config"][
        "api_key"
    ] == (REDACTED_VALUE)
    assert "sk-literal" not in config.model_dump_json()
    assert "hunter2" not in repr(config)
    assert "hunter2" not in str(config)
    assert "${env.VLLM_API_KEY}" in repr(config)


def test_enclosing_models_print_the_override_redacted() -> None:
    """The OGX configuration, as the startup log prints it, shows no literal secret."""
    ogx = OgxConfiguration.model_validate(
        {
            "use_as_library_client": True,
            "config": {"baseline": "empty", "native_override": OVERRIDE},
        }
    )
    text = f"{ogx}"
    assert "sk-literal" not in text
    assert "hunter2" not in text
    assert "https://api.example" in text
