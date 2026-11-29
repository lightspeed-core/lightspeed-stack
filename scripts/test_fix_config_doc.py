"""Behavioral tests for the configuration documentation filter."""

import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest

SCRIPT: Final = Path(__file__).with_name("fix_config_doc.py")


def run_filter(source: str) -> str:
    """Run the filter on Markdown supplied via stdin and return its output."""
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=source,
        text=True,
        capture_output=True,
        timeout=5,
        check=True,
    )
    return result.stdout


@pytest.mark.parametrize(
    ("separator", "expected"),
    [
        ("|--   | ---  |", "|-------|--------------|"),
        ("| :--- | :---: |", "|:------|:------------:|"),
        ("| ---: | --- |", "|------:|--------------|"),
    ],
)
def test_delimiter_fills_columns_with_dashes(separator: str, expected: str) -> None:
    """Fill the delimiter to each column's width and preserve alignment markers."""
    # Include a body row of dashes to check that only the separator is filled.
    output = run_filter(
        f"| Field | Description |\n{separator}\n| path | Longer value |\n| --- | --- |\n"
    )

    assert output.splitlines() == [
        "| Field | Description  |",
        expected,
        "| path  | Longer value |",
        "| ---   | ---          |",
    ]
    # A second pass should produce the same column widths.
    assert run_filter(output) == output


def test_multiline_row_keeps_the_following_rows_in_the_table() -> None:
    """Join continuation lines, including one that ends with an escaped pipe."""
    output = run_filter(
        "| Field | Description |\n"
        "| --- | --- |\n"
        "| ssl | Select one:\n"
        "  - A \\|\n"
        "  - B |\n"
        "| parallel | Run checks in parallel |\n"
    )

    heading, separator, ssl, parallel = output.splitlines()
    assert len(heading) == len(separator) == len(ssl) == len(parallel)
    assert r"Select one:<br />- A \|<br />- B" in ssl
    assert parallel.startswith("| parallel | Run checks in parallel")


def test_escaped_pipe_and_double_backslash_in_table_at_eof() -> None:
    """Keep a literal pipe inside a cell and recognize a pipe after two slashes."""
    output = run_filter(
        "| Field | Description |\n| --- | --- |\n| path \\\\| A \\| B |"
    )

    heading, separator, row = output.splitlines()
    assert len(heading) == len(separator) == len(row)
    assert row == r"| path \\ | A \| B      |"


@pytest.mark.parametrize("row", ["| field |", "| field | description | extra |"])
def test_inconsistent_columns_preserve_the_original_table(row: str) -> None:
    """Pass through tables that cannot be aligned using the header's columns."""
    source = f"| Field | Description |\n| --- | --- |\n{row}\n\nNext paragraph.\n"

    assert run_filter(source) == source


def test_row_without_a_trailing_pipe_leaves_the_next_section_intact() -> None:
    """A row may omit its final pipe without consuming subsequent prose."""
    output = run_filter(
        "| Field | Description |\n| --- | --- |\n| field | Value\n"
        "\nA paragraph.\n## Next section\n"
    )

    assert output.endswith("\n\nA paragraph.\n## Next section\n")
    assert "<br />" not in output


@pytest.mark.parametrize(
    ("next_heading", "expected_heading"),
    [("# 📋 Components", "# 📋 Configuration schema"), ("## Next", "## Next")],
)
def test_base_url_ends_at_the_next_peer_or_parent_heading(
    next_heading: str, expected_heading: str
) -> None:
    """Drop the full Base URL section and process the heading that ends it."""
    source = (
        "# Documentation\n## 🌍 Base URL\n\n"
        "| URL | Description |\n| --- | --- |\n| / | Default |\n"
        "### Mirrors\n| /mirror | Mirror |\n\n\n"
        f"{next_heading}\nConfiguration fields\n"
    )

    assert (
        run_filter(source)
        == f"# Documentation\n{expected_heading}\nConfiguration fields\n"
    )


def test_base_url_without_blank_lines_keeps_components() -> None:
    """Preserve the next heading even when Base URL contains fewer lines."""
    source = "## 🌍 Base URL\n| URL | Description |\n# 📋 Components\n"

    assert run_filter(source) == "# 📋 Configuration schema\n"
