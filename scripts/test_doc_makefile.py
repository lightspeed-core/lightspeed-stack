"""Regression tests for publishing generated documentation from Make."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest

from scripts.fix_config_doc import process_documentation

MAKEFILE: Final = Path(__file__).resolve().parents[1] / "Makefile"


@pytest.mark.skipif(shutil.which("make") is None, reason="Make is required")
@pytest.mark.parametrize("filter_exit_code", [0, 1])
def test_config_markdown_publishes_only_on_success(
    tmp_path: Path, filter_exit_code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    """Clean up private files and preserve the existing artifact on failure."""
    raw_lines = ["# 🛠️ APIs\n", "# 📋 Components\n", "\n", "Configuration fields.\n"]
    process_documentation(raw_lines)
    generated_markdown = capsys.readouterr().out
    assert generated_markdown == "# 📋 Configuration schema\n\nConfiguration fields.\n"

    shutil.copyfile(MAKEFILE, tmp_path / "Makefile")
    docs = tmp_path / "docs" / "user_doc"
    docs.mkdir(parents=True)
    (docs / "config.json").write_text("{}\n", encoding="utf-8")
    markdown = docs / "config.md"
    markdown.write_text("previous artifact\n", encoding="utf-8")
    unrelated = tmp_path / "output.md"
    unrelated.write_text("user file\n", encoding="utf-8")

    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copyfile(
        MAKEFILE.parent / "scripts" / "fix_config_doc.py", scripts / "fix_config_doc.py"
    )
    uv = tmp_path / "uv"
    uv.write_text(
        "#!/bin/bash\n"
        "set -eu\n"
        'if [[ "$2" == openapi-to-markdown ]]; then\n'
        '    printf "%s" "$RAW_CONFIG_MARKDOWN" > "${@: -1}"\n'
        "else\n"
        '    "$TEST_PYTHON" "${@:3}"\n'
        # Fail after the filter has written its output to the staging file.
        '    exit "$FILTER_EXIT_CODE"\nfi\n',
        encoding="utf-8",
    )
    uv.chmod(0o755)
    result = subprocess.run(
        ["make", "-B", "-o", "docs/user_doc/config.json", "docs/user_doc/config.md"],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": os.pathsep.join((str(tmp_path), os.environ["PATH"])),
            "RAW_CONFIG_MARKDOWN": "".join(raw_lines),
            "TEST_PYTHON": sys.executable,
            "FILTER_EXIT_CODE": str(filter_exit_code),
        },
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )

    expected = "previous artifact\n" if filter_exit_code else generated_markdown
    assert (result.returncode == 0) == (filter_exit_code == 0), result.stderr
    assert markdown.read_text(encoding="utf-8") == expected
    assert unrelated.read_text(encoding="utf-8") == "user file\n"
    assert sorted(path.name for path in docs.iterdir()) == ["config.json", "config.md"]
