"""Unit tests for the in-memory conversion of a legacy two-file configuration.

0.8 removed ``ogx.library_client_config_path`` from the configuration model.
A file that still carries it is converted when it is loaded, as
``--migrate-config`` converts it on disk, so the deployment keeps running
and one ERROR line names the command (the compatibility ends with the OGX
removal). A file that mixes the legacy path with unified inputs, or whose
run.yaml cannot be read, is still refused.
"""

import logging
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from configuration import AppConfig
from ogx_configuration import (
    convert_legacy_config_at_load,
    legacy_run_yaml_path,
    migrate_config_dumb,
    migrate_legacy_config_dict,
)

RUN_YAML: dict[str, Any] = {
    "version": 2,
    "apis": ["inference"],
    "providers": {
        "inference": [
            {
                "provider_id": "openai",
                "provider_type": "remote::openai",
                "config": {"api_key": "${env.OPENAI_API_KEY}"},
            }
        ]
    },
}

BASE = """
name: legacy deployment
service:
  host: localhost
  port: 8080
  auth_enabled: false
  workers: 1
  color_log: true
  access_log: true
user_data_collection:
  feedback_enabled: false
mcp_servers: []
"""


def _write_pair(
    tmp_path: Path, ogx_key: str = "ogx", extra: str = "", run_name: str = "run.yaml"
) -> Path:
    """Write a legacy lightspeed-stack.yaml next to its run.yaml; return the config path."""
    (tmp_path / run_name).write_text(yaml.dump(RUN_YAML), encoding="utf-8")
    config = tmp_path / "lightspeed-stack.yaml"
    config.write_text(
        BASE + f"""{ogx_key}:
  use_as_library_client: true
  library_client_config_path: {run_name}
""" + extra,
        encoding="utf-8",
    )
    return config


def _error_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the ERROR records of the configuration loader."""
    return [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]


@pytest.mark.parametrize("ogx_key", ["ogx", "llama_stack"])
def test_legacy_pair_is_converted_at_load(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    ogx_key: str,
) -> None:
    """A two-file configuration loads as its unified form and says how to convert it."""
    config = _write_pair(tmp_path, ogx_key)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    cfg = AppConfig()
    with caplog.at_level(logging.ERROR, logger="lightspeed_stack.ogx_configuration"):
        cfg.load_configuration(str(config))

    ogx = cfg.ogx_configuration
    assert ogx.use_as_library_client is True
    assert ogx.config is not None
    assert ogx.config.baseline == "empty"
    # the run.yaml is lifted raw: its ${env.*} references are left for OGX
    assert ogx.config.native_override == RUN_YAML
    errors = _error_lines(caplog)
    assert len(errors) == 1
    assert "legacy two-file configuration" in errors[0]
    assert "--migrate-config --run-yaml run.yaml -c" in errors[0]
    assert "OGX is removed" in errors[0]


def test_legacy_marker_follows_the_conversion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``config_format_version: legacy`` on a converted file becomes unified, so it loads."""
    config = _write_pair(tmp_path, extra="config_format_version: legacy\n")
    monkeypatch.chdir(tmp_path)
    cfg = AppConfig()
    cfg.load_configuration(str(config))
    assert cfg.configuration.config_format_version == "unified"


def test_mixed_legacy_and_unified_is_still_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A file with the legacy path next to inference.providers is not converted."""
    config = _write_pair(
        tmp_path,
        extra="""inference:
  providers:
    - type: openai
      api_key_env: OPENAI_API_KEY
""",
    )
    monkeypatch.chdir(tmp_path)
    with (
        caplog.at_level(logging.ERROR, logger="lightspeed_stack.ogx_configuration"),
        pytest.raises(ValidationError, match="--migrate-config"),
    ):
        AppConfig().load_configuration(str(config))
    assert _error_lines(caplog) == []


def test_missing_run_yaml_is_refused_with_a_pointer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """When the named run.yaml is not there, the file is refused and the log says so."""
    config = _write_pair(tmp_path)
    (tmp_path / "run.yaml").unlink()
    monkeypatch.chdir(tmp_path)
    with (
        caplog.at_level(logging.ERROR, logger="lightspeed_stack.ogx_configuration"),
        pytest.raises(ValidationError, match="--migrate-config"),
    ):
        AppConfig().load_configuration(str(config))
    errors = _error_lines(caplog)
    assert len(errors) == 1
    assert "cannot be read" in errors[0]


def test_unified_files_are_left_alone() -> None:
    """A unified configuration passes through the conversion untouched."""
    unified = {
        "ogx": {"use_as_library_client": True, "config": {"baseline": "default"}}
    }
    assert legacy_run_yaml_path(unified) is None
    assert convert_legacy_config_at_load(unified, "x.yaml") is unified
    remote = {"ogx": {"url": "http://localhost:8321"}}
    assert convert_legacy_config_at_load(remote, "x.yaml") is remote


def test_dict_conversion_matches_the_migration_tool(tmp_path: Path) -> None:
    """The loader's conversion and ``--migrate-config`` produce the same file."""
    config = _write_pair(
        tmp_path, "llama_stack", extra="config_format_version: legacy\n"
    )
    out = tmp_path / "unified.yaml"
    migrate_config_dumb(str(tmp_path / "run.yaml"), str(config), str(out))
    from_tool = yaml.safe_load(out.read_text(encoding="utf-8"))
    original = yaml.safe_load(config.read_text(encoding="utf-8"))
    assert migrate_legacy_config_dict(original, RUN_YAML) == from_tool
    assert "llama_stack" not in from_tool
    assert "library_client_config_path" not in from_tool["ogx"]
    assert from_tool["config_format_version"] == "unified"
