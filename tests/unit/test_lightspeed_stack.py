"""Unit tests for functions defined in src/lightspeed_stack.py."""

import logging
from pathlib import Path

import pytest
import yaml

import lightspeed_stack
from configuration import AppConfig
from lightspeed_stack import create_argument_parser, main

CONTEXT_WINDOWS_DEPRECATION_MARKER = "DEPRECATED: inference.context_windows"

SERVER_MODE_SECTION = """
ogx:
  use_as_library_client: false
  url: http://localhost:8321
  api_key: xyzzy
"""

COMMON_CONFIG_SECTIONS = """
name: test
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


def test_create_argument_parser() -> None:
    """Test for create_argument_parser function.

    Verify that create_argument_parser returns a parser instance.

    Asserts the factory function returns a non-None argument parser
    object and does not exercise parsing behavior.
    """
    arg_parser = create_argument_parser()
    # nothing more to test w/o actual parsing is done
    assert arg_parser is not None


def test_argument_parser_accepts_migrate_flags() -> None:
    """The parser accepts --migrate-config, --run-yaml, and --migrate-output."""
    args = create_argument_parser().parse_args(
        [
            "--migrate-config",
            "--run-yaml",
            "run.yaml",
            "-c",
            "lightspeed-stack.yaml",
            "--migrate-output",
            "unified.yaml",
        ]
    )
    assert args.migrate_config is True
    assert args.run_yaml == "run.yaml"
    assert args.config_file == "lightspeed-stack.yaml"
    assert args.migrate_output == "unified.yaml"


def test_main_migrate_config_writes_unified_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--migrate-config` migrates the legacy pair and exits without starting the service."""
    run_path = tmp_path / "run.yaml"
    run_path.write_text(
        yaml.dump({"version": 2, "apis": ["inference"]}), encoding="utf-8"
    )
    lcs_path = tmp_path / "lightspeed-stack.yaml"
    lcs_path.write_text(
        yaml.dump(
            {
                "name": "LCS",
                "ogx": {
                    "use_as_library_client": True,
                    "library_client_config_path": "run.yaml",
                },
            }
        ),
        encoding="utf-8",
    )
    out_path = tmp_path / "unified.yaml"
    monkeypatch.setattr(
        "sys.argv",
        [
            "lightspeed-stack",
            "--migrate-config",
            "--run-yaml",
            str(run_path),
            "-c",
            str(lcs_path),
            "--migrate-output",
            str(out_path),
        ],
    )

    main()  # returns early, never starts uvicorn

    migrated = yaml.safe_load(out_path.read_text(encoding="utf-8"))
    assert "library_client_config_path" not in migrated["ogx"]
    assert migrated["ogx"]["config"]["baseline"] == "empty"
    assert migrated["ogx"]["config"]["native_override"] == {
        "version": 2,
        "apis": ["inference"],
    }


def test_main_migrate_config_requires_run_yaml_and_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--migrate-config` without --run-yaml / --migrate-output exits with status 1."""
    monkeypatch.setattr(
        "sys.argv",
        ["lightspeed-stack", "--migrate-config", "-c", "lightspeed-stack.yaml"],
    )
    with pytest.raises(SystemExit):
        main()


def run_main_with_config(
    config_yaml: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run main() against a config file, with the runners stubbed out.

    Writes ``config_yaml`` to a temporary file, points argv at it, replaces
    the module-level configuration singleton with a fresh AppConfig (so the
    shared singleton is not mutated for other tests), and stubs the quota
    scheduler and uvicorn runners.
    """
    cfg_file = tmp_path / "lightspeed-stack.yaml"
    cfg_file.write_text(config_yaml, encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["lightspeed-stack", "-c", str(cfg_file)])
    monkeypatch.setattr(lightspeed_stack, "configuration", AppConfig())
    monkeypatch.setattr(lightspeed_stack, "start_quota_scheduler", lambda _: None)
    monkeypatch.setattr(lightspeed_stack, "start_uvicorn", lambda _: None)
    main()


def test_main_rejects_legacy_two_file_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A config that still names library_client_config_path fails at startup (LCORE-3695).

    The two-file setup was removed in 0.8; startup ends with one ERROR block
    that names --migrate-config, and exit 1.
    """
    run_yaml = tmp_path / "run.yaml"
    run_yaml.write_text("version: 2\n", encoding="utf-8")
    config_yaml = COMMON_CONFIG_SECTIONS + f"""
ogx:
  use_as_library_client: true
  library_client_config_path: {run_yaml}
"""
    with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exc:
        run_main_with_config(config_yaml, tmp_path, monkeypatch)
    assert exc.value.code == 1
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "lightspeed-stack --migrate-config" in errors[0]


def test_main_reports_an_invalid_configuration_without_a_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A configuration the model rejects ends in one readable ERROR block and exit 1."""
    config_yaml = COMMON_CONFIG_SECTIONS + """
ogx:
  use_as_library_client: true
  config:
    baseline: default
  no_such_field: 1
"""
    with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exc:
        run_main_with_config(config_yaml, tmp_path, monkeypatch)
    assert exc.value.code == 1
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "is invalid" in errors[0]
    assert "no_such_field" in errors[0]


def test_main_reports_a_missing_environment_variable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An unset ${env.*} reference ends in one ERROR line naming it and exit 1."""
    monkeypatch.delenv("LCS_TEST_UNSET_VAR", raising=False)
    config_yaml = COMMON_CONFIG_SECTIONS + """
ogx:
  use_as_library_client: false
  url: ${env.LCS_TEST_UNSET_VAR}
"""
    with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exc:
        run_main_with_config(config_yaml, tmp_path, monkeypatch)
    assert exc.value.code == 1
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "LCS_TEST_UNSET_VAR" in errors[0]


def test_main_reports_a_missing_configuration_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A path that does not exist ends in one ERROR line and exit 1."""
    monkeypatch.setattr(
        "sys.argv", ["lightspeed-stack", "-c", str(tmp_path / "nope.yaml")]
    )
    monkeypatch.setattr(lightspeed_stack, "configuration", AppConfig())
    with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "cannot be loaded" in errors[0]


def test_main_reports_an_empty_configuration_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A file without a top-level mapping ends in one ERROR line and exit 1."""
    empty = tmp_path / "empty.yaml"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["lightspeed-stack", "-c", str(empty)])
    monkeypatch.setattr(lightspeed_stack, "configuration", AppConfig())
    with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "cannot be loaded" in errors[0]
    assert "mapping at the top level" in errors[0]


def test_main_does_not_warn_in_unified_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A unified-mode config (ogx.config) starts cleanly."""
    config_yaml = COMMON_CONFIG_SECTIONS + """
ogx:
  use_as_library_client: true
  config:
    baseline: default
"""
    with caplog.at_level(logging.WARNING):
        run_main_with_config(config_yaml, tmp_path, monkeypatch)
    assert not any(r.levelno >= logging.ERROR for r in caplog.records)


def test_main_does_not_warn_in_server_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A server-mode config (url) starts cleanly."""
    config_yaml = COMMON_CONFIG_SECTIONS + SERVER_MODE_SECTION
    with caplog.at_level(logging.WARNING):
        run_main_with_config(config_yaml, tmp_path, monkeypatch)
    assert not any(r.levelno >= logging.ERROR for r in caplog.records)


@pytest.mark.parametrize(
    ("inference_section", "expected_warnings"),
    [
        pytest.param(
            "inference:\n  context_windows:\n    openai/gpt-5.6-luna: 2000\n",
            1,
            id="map-set",
        ),
        pytest.param("inference:\n  context_windows: {}\n", 0, id="map-empty"),
        pytest.param("", 0, id="map-absent"),
    ],
)
def test_main_warns_on_deprecated_context_windows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    inference_section: str,
    expected_warnings: int,
) -> None:
    """A non-empty inference.context_windows map emits one deprecation WARN."""
    config_yaml = COMMON_CONFIG_SECTIONS + SERVER_MODE_SECTION + inference_section
    with caplog.at_level(logging.WARNING):
        run_main_with_config(config_yaml, tmp_path, monkeypatch)
    warnings = [
        r.getMessage()
        for r in caplog.records
        if CONTEXT_WINDOWS_DEPRECATION_MARKER in r.getMessage()
    ]
    assert len(warnings) == expected_warnings
    # the WARN says where the windows go now
    assert all("metadata.context_window" in message for message in warnings)
