"""Regression tests for the developer documentation index generator."""

from pathlib import Path

import pytest

from scripts.gen_doc import generate_documentation_on_path, main


def test_main_generates_readme_indexes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Index Python modules in sorted order and honor directory exclusions."""
    included = ("src/nested", "tests/unit")
    excluded = (
        "src/pii_redaction_engine",
        "src/lightspeed_stack.egg-info",
        "src/__pycache__",
        "src/.ruff_cache",
        "src/.mypy_cache",
        "tests/integration",
        "tests/e2e",
    )
    for directory in (*included, *excluded):
        (tmp_path / directory).mkdir(parents=True)

    source = tmp_path / "src"
    (source / "README.md").write_text("Old index\n", encoding="utf-8")
    (source / "with_docstring.py").write_text(
        '"""Résumé of the module.\n\nMore details.\n"""\n', encoding="utf-8"
    )
    (source / "no_docstring.py").write_text("value = 1\n", encoding="utf-8")
    (source / "invalid.py").write_text("def invalid(\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    main()

    assert Path.cwd() == tmp_path
    assert (source / "README.md").read_text(encoding="utf-8") == (
        "# List of source files stored in `src` directory\n\n"
        "## [invalid.py](invalid.py)\n\n\n"
        "## [no_docstring.py](no_docstring.py)\n\n\n"
        "## [with_docstring.py](with_docstring.py)\n\nRésumé of the module.\n\n"
    )
    for directory in included:
        assert (tmp_path / directory / "README.md").is_file()
    for directory in excluded:
        assert not (tmp_path / directory / "README.md").exists()


def test_generation_restores_working_directory_on_decoding_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Restore the working directory when a Python file cannot be decoded."""
    source = tmp_path / "src"
    source.mkdir()
    (source / "invalid_encoding.py").write_bytes(b"\xff")
    monkeypatch.chdir(tmp_path)

    with pytest.raises(UnicodeDecodeError):
        generate_documentation_on_path(source)

    assert Path.cwd() == tmp_path
