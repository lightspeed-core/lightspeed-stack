"""Unit tests for applying the derived ``inference.providers`` when a configuration is loaded.

The derivation itself is covered in ``test_inference_provider_derivation``.
Here: the loader adds the derived providers to a file that declares none
and logs one ERROR line with the block to paste, ``--migrate-config`` writes
the same block as a comment, and an unset variable the derived provider
carries is reported with its origin.
"""

import logging
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from ogx.core.stack import EnvVarError

from configuration import AppConfig
from models.config import OpenAIInferenceProviderEntry
from ogx_configuration import (
    derive_inference_providers,
    derive_inference_providers_at_load,
    inference_providers_snippet,
    migrate_config_dumb,
)
from utils.checks import InvalidConfigurationError

OPENAI = {
    "provider_id": "openai",
    "provider_type": "remote::openai",
    "config": {"api_key": "${env.OPENAI_API_KEY}", "base_url": "https://api.example"},
}
MODELS = [
    {
        "model_id": "gpt-4o-mini",
        "provider_id": "openai",
        "provider_model_id": "gpt-4o-mini",
        "model_type": "llm",
    },
    {"model_id": "gpt-4o", "provider_id": "openai", "provider_model_id": "gpt-4o"},
]


def _unified(
    providers: list[dict[str, Any]],
    models: list[dict[str, Any]] | None = None,
    *,
    v2: bool = False,
    inference: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a lift-and-shift configuration carrying ``providers`` and ``models``."""
    override: dict[str, Any] = {"version": 2, "providers": {"inference": providers}}
    if models is not None:
        if v2:
            override["registered_resources"] = {"models": models}
        else:
            override["models"] = models
    config: dict[str, Any] = {
        "ogx": {
            "use_as_library_client": True,
            "config": {"baseline": "empty", "native_override": override},
        }
    }
    if inference is not None:
        config["inference"] = inference
    return config


def test_declared_providers_and_nothing_to_derive_return_the_same_object() -> None:
    """A declared list, remote mode, the shipped baseline and an empty override pass through."""
    declared = {"providers": [{"type": "vllm", "config": {"base_url": "http://v"}}]}
    for config in (
        _unified([OPENAI], MODELS, inference=declared),
        _unified([OPENAI], MODELS, inference={"providers": []}),
        {"ogx": {"url": "http://localhost:8321"}},
        {"ogx": {"use_as_library_client": True, "config": {"baseline": "default"}}},
        _unified([]),
    ):
        assert derive_inference_providers_at_load(config, "x.yaml") is config


def test_loader_adds_the_providers_and_logs_the_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A lift-and-shift file loads with derived providers, the key resolved, and one ERROR."""
    literal = dict(
        OPENAI,
        provider_id="literal",
        config={"api_key": "sk-LITERALKEY", "client_secret": "${env.LCS_T_SECRET}"},
    )
    config = _unified([OPENAI, literal], MODELS)
    config.update(
        {
            "name": "migrated",
            "service": {"host": "localhost", "port": 8080, "auth_enabled": False},
            "user_data_collection": {"feedback_enabled": False},
            "inference": {"default_model": "gpt-4o-mini", "default_provider": "openai"},
            "mcp_servers": [],
        }
    )
    path = tmp_path / "lightspeed-stack.yaml"
    path.write_text(yaml.dump(config), encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-unit")
    monkeypatch.setenv("LCS_T_SECRET", "cs-RESOLVED")
    cfg = AppConfig()
    with caplog.at_level(logging.ERROR, logger="lightspeed_stack.ogx_configuration"):
        cfg.load_configuration(str(path))
    providers = cfg.inference.providers
    assert [p.id for p in providers] == ["openai", "literal"]
    openai = providers[0]
    assert isinstance(openai, OpenAIInferenceProviderEntry)
    assert openai.skip_model_discovery is True
    assert [m.name for m in openai.allowed_models] == ["gpt-4o-mini", "gpt-4o"]
    assert openai.config.api_key is not None
    assert openai.config.api_key.get_secret_value() == "sk-unit"
    # the override itself stays raw for OGX
    assert cfg.ogx_configuration.config is not None
    override = cast(dict[str, Any], cfg.ogx_configuration.config.native_override)
    assert override["providers"]["inference"][0]["config"]["api_key"] == (
        "${env.OPENAI_API_KEY}"
    )
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "declares no inference.providers" in errors[0]
    assert "skip_model_discovery: true" in errors[0]
    assert "OGX is removed" in errors[0]
    # the literal key is masked in the log, the reference printed as written
    assert "sk-LITERALKEY" not in errors[0]
    assert "${env.LCS_T_SECRET}" in errors[0]
    # the resolved secret in extra never reaches the printed configuration
    printed = str(cfg.configuration) + cfg.configuration.model_dump_json()
    assert "cs-RESOLVED" not in printed
    assert "sk-LITERALKEY" not in printed


def test_unset_variable_of_a_derived_provider_is_reported_with_its_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unset ${env.*} the derived provider carries names the OGX providers as its origin."""
    config = _unified([OPENAI], MODELS)
    config.update(
        {
            "name": "migrated",
            "service": {"host": "localhost", "port": 8080, "auth_enabled": False},
            "user_data_collection": {"feedback_enabled": False},
            "mcp_servers": [],
        }
    )
    path = tmp_path / "lightspeed-stack.yaml"
    path.write_text(yaml.dump(config), encoding="utf-8")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(InvalidConfigurationError, match="derived from the OGX") as exc:
        AppConfig().load_configuration(str(path))
    assert "OPENAI_API_KEY" in str(exc.value)


def test_snippet_is_the_providers_list_with_secrets_redacted() -> None:
    """The snippet is the providers list alone; a literal secret is masked, a reference kept."""
    literal = dict(
        OPENAI, config={"api_key": "sk-literal", "base_url": "https://api.example"}
    )
    derived = derive_inference_providers(
        _unified([literal, dict(OPENAI, provider_id="other")])
    )
    parsed = yaml.safe_load(inference_providers_snippet(derived))
    assert list(parsed) == ["providers"]
    assert parsed["providers"][0]["config"]["api_key"] == "**********"
    assert parsed["providers"][1]["config"]["api_key"] == "${env.OPENAI_API_KEY}"
    assert (
        derived[0]["config"]["api_key"] == "sk-literal"
    )  # the runtime value is untouched


def test_migration_tool_appends_the_block_as_a_comment(tmp_path: Path) -> None:
    """``--migrate-config`` writes the derived block as comments the operator can adopt."""
    literal = dict(OPENAI, config={"api_key": "sk-LITERALKEY"})
    run_yaml = {"version": 2, "providers": {"inference": [literal]}, "models": MODELS}
    (tmp_path / "run.yaml").write_text(yaml.dump(run_yaml), encoding="utf-8")
    (tmp_path / "lightspeed-stack.yaml").write_text(
        yaml.dump(
            {
                "name": "legacy",
                "ogx": {
                    "use_as_library_client": True,
                    "library_client_config_path": "run.yaml",
                },
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "unified.yaml"
    migrate_config_dumb(
        str(tmp_path / "run.yaml"), str(tmp_path / "lightspeed-stack.yaml"), str(out)
    )
    text = out.read_text(encoding="utf-8")
    loaded = yaml.safe_load(text)
    assert (
        "inference" not in loaded
    )  # the block is a comment, the file itself is unchanged
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line == "# providers:")
    commented = "\n".join(
        line[2:] if line.startswith("# ") else line[1:]
        for line in lines[start:]
        if line.startswith("#")
    )
    block = yaml.safe_load(commented)["providers"][0]
    assert block["id"] == "openai"
    assert block["config"]["api_key"] == "**********"
    assert "sk-LITERALKEY" not in text[text.index("# providers:") :]


def test_an_unrelated_unset_variable_is_not_blamed_on_the_derivation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unset ${env.*} elsewhere in the file raises the plain EnvVarError."""
    config = _unified([OPENAI], MODELS)
    config.update(
        {
            "name": "migrated",
            "service": {"host": "${env.LCS_TEST_UNSET_HOST}", "port": 8080},
            "user_data_collection": {"feedback_enabled": False},
            "mcp_servers": [],
        }
    )
    path = tmp_path / "lightspeed-stack.yaml"
    path.write_text(yaml.dump(config), encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-unit")
    monkeypatch.delenv("LCS_TEST_UNSET_HOST", raising=False)
    with pytest.raises(EnvVarError, match="LCS_TEST_UNSET_HOST"):
        AppConfig().load_configuration(str(path))


def test_a_converted_two_file_pair_gets_its_providers_derived(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The two-file conversion runs first, so the lifted run.yaml feeds the derivation."""
    run_yaml = {
        "version": 2,
        "providers": {"inference": [OPENAI]},
        "registered_resources": {"models": MODELS},
    }
    (tmp_path / "run.yaml").write_text(yaml.dump(run_yaml), encoding="utf-8")
    config = tmp_path / "lightspeed-stack.yaml"
    config.write_text(
        yaml.dump(
            {
                "name": "legacy pair",
                "service": {"host": "localhost", "port": 8080, "auth_enabled": False},
                "user_data_collection": {"feedback_enabled": False},
                "mcp_servers": [],
                "inference": {
                    "default_model": "gpt-4o-mini",
                    "default_provider": "openai",
                },
                "ogx": {
                    "use_as_library_client": True,
                    "library_client_config_path": "run.yaml",
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-unit")
    cfg = AppConfig()
    with caplog.at_level(logging.ERROR, logger="lightspeed_stack.ogx_configuration"):
        cfg.load_configuration(str(config))
    assert cfg.ogx_configuration.config is not None
    assert cfg.ogx_configuration.config.baseline == "empty"
    assert [p.id for p in cfg.inference.providers] == ["openai"]
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert any("legacy two-file" in e for e in errors)
    assert any("declares no inference.providers" in e for e in errors)
