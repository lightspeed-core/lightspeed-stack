"""Regression tests for the configuration documentation filter."""

import pytest

from scripts.fix_config_doc import align_markdown_table, process_documentation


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
    lines = [
        "| Field | Description |",
        separator,
        "| path | Longer value |",
        "| --- | --- |",
    ]
    output, end = align_markdown_table(lines, 0)

    assert end == len(lines)
    assert output.splitlines() == [
        "| Field | Description  |",
        expected,
        "| path  | Longer value |",
        "| ---   | ---          |",
    ]
    # A second pass should produce the same column widths.
    assert align_markdown_table(output.splitlines(), 0) == (output, end)


def test_multiline_row_keeps_the_following_rows_in_the_table() -> None:
    """Join continuation lines, including one that ends with an escaped pipe."""
    lines = [
        "| Field | Description |",
        "| --- | --- |",
        "| ssl | Select one:",
        r"  - A \|",
        "  - B |",
        "| parallel | Run checks in parallel |",
    ]
    output, end = align_markdown_table(lines, 0)

    assert end == len(lines)
    heading, separator, ssl, parallel = output.splitlines()
    assert len(heading) == len(separator) == len(ssl) == len(parallel)
    assert r"Select one:<br />- A \|<br />- B" in ssl
    assert parallel.startswith("| parallel | Run checks in parallel")


def test_escaped_pipe_and_double_backslash_in_table_at_eof() -> None:
    """Keep a literal pipe inside a cell and recognize a pipe after two slashes."""
    lines = ["| Field | Description |", "| --- | --- |", r"| path \\| A \| B |"]
    output, end = align_markdown_table(lines, 0)

    assert end == len(lines)
    heading, separator, row = output.splitlines()
    assert len(heading) == len(separator) == len(row)
    assert row == r"| path \\ | A \| B      |"


@pytest.mark.parametrize("row", ["| field |", "| field | description | extra |"])
def test_inconsistent_columns_preserve_the_original_table(row: str) -> None:
    """Pass through tables that cannot be aligned using the header's columns."""
    table = ["| Field | Description |", "| --- | --- |", row]
    lines = [*table, "", "Next paragraph."]

    assert align_markdown_table(lines, 0) == ("\n".join(table), len(table))


def test_row_without_a_trailing_pipe_leaves_the_next_section_intact(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A row may omit its final pipe without consuming subsequent prose."""
    lines = [
        "| Field | Description |\n",
        "| --- | --- |\n",
        "| field | Value\n",
        "\n",
        "A paragraph.\n",
        "## Next section\n",
    ]
    process_documentation(lines)

    output = capsys.readouterr().out
    assert output.endswith("\n\nA paragraph.\n## Next section\n")
    assert "<br />" not in output


@pytest.mark.parametrize(
    ("next_heading", "expected_heading"),
    [("# 📋 Components", "# 📋 Configuration schema"), ("## Next", "## Next")],
)
def test_base_url_ends_at_the_next_peer_or_parent_heading(
    next_heading: str, expected_heading: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Drop the full Base URL section and process the heading that ends it."""
    lines = [
        "# Documentation\n",
        "## 🌍 Base URL\n",
        "\n",
        "| URL | Description |\n",
        "| --- | --- |\n",
        "| / | Default |\n",
        "### Mirrors\n",
        "| /mirror | Mirror |\n",
        "\n",
        "\n",
        f"{next_heading}\n",
        "Configuration fields\n",
    ]
    process_documentation(lines)

    assert (
        capsys.readouterr().out
        == f"# Documentation\n{expected_heading}\nConfiguration fields\n"
    )


def test_base_url_without_blank_lines_keeps_components(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Preserve the next heading even when Base URL contains fewer lines."""
    lines = ["## 🌍 Base URL\n", "| URL | Description |\n", "# 📋 Components\n"]
    process_documentation(lines)

    assert capsys.readouterr().out == "# 📋 Configuration schema\n"
