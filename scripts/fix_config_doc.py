#!/usr/bin/env python3

"""Clean up headings and tables in the generated configuration documentation."""

import fileinput
import re
from typing import Final

HEADING: Final = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]|$)")

# Separator cells contain dashes and may have an alignment colon at either edge.
TABLE_DELIMITER: Final = re.compile(r":?-+:?")

# Match each backslash and its escaped character together. A pipe after an
# even number of backslashes is a delimiter. Slicing preserves the escapes.
PIPE_OR_ESCAPE: Final = re.compile(r"\\.|\|")


def split_table_line(line: str) -> list[str]:
    """Split on unescaped pipes, retaining any empty cells at the edges."""
    cells = []
    start = 0
    for match in PIPE_OR_ESCAPE.finditer(line):
        if match[0] == "|":
            cells.append(line[start : match.start()])
            start = match.end()
    cells.append(line[start:])
    return cells


def collect_table_row(lines: list[str], start: int) -> tuple[str, int]:
    """Join a generated row's continuation lines and return the next line index."""
    row = lines[start].strip()
    # The generator writes the closing pipe after the full description. That
    # pipe leaves an empty final segment when the row is complete.
    if split_table_line(row)[-1]:
        for index in range(start + 1, len(lines)):
            line = lines[index].strip()
            # A new row or heading ends the search. A line containing only
            # a pipe can still close the current row.
            if HEADING.match(line) or (line.startswith("|") and line != "|"):
                break
            if line and not split_table_line(line)[-1]:
                # Pipe tables need one source line per row. HTML breaks
                # preserve the description's line breaks when rendered.
                row = "<br />".join(part.strip() for part in lines[start : index + 1])
                return row, index + 1
    return row, start + 1


def align_markdown_table(lines: list[str], start: int) -> tuple[str, int]:
    """Align a table or preserve its original lines if column counts differ."""
    rows = []
    end = start
    while end < len(lines) and lines[end].startswith("|"):
        row_text, end = collect_table_row(lines, end)
        cells = split_table_line(row_text)
        # Drop the empty segments created by the outer pipes. Empty cells
        # between delimiters are part of the table.
        cells = cells[1:] if cells[-1] else cells[1:-1]
        rows.append([cell.strip() for cell in cells])

    # The header sets the column count. Keep the original text if aligning
    # the table would require dropping or adding cells.
    columns = len(rows[0])
    if not columns or any(len(row) != columns for row in rows):
        return "\n".join(lines[start:end]), end

    # Markdown puts the separator directly below the header. Every cell in
    # that row must match the separator syntax.
    has_delimiter = len(rows) > 1 and all(
        TABLE_DELIMITER.fullmatch(cell) for cell in rows[1]
    )
    # Measure the header and body so a second pass keeps the same widths.
    content_rows = [rows[0], *rows[2:]] if has_delimiter else rows
    # Reserve a dash for empty columns even when both edges contain colons.
    minimum_width = 1 if has_delimiter else 0
    # Size each column to fit its longest cell, with the minimum as a floor.
    widths = [
        max(minimum_width, max(len(row[column]) for row in content_rows))
        for column in range(columns)
    ]
    formatted_rows = []
    for index, row in enumerate(rows):
        if index == 1 and has_delimiter:
            # Keep the dash or colon at each edge and fill the column between
            # them. The two edge characters also fill the usual cell margins.
            filled = [
                cell[0] + "-" * width + cell[-1]
                for cell, width in zip(row, widths, strict=True)
            ]
            # Place the pipes directly against the filled cells.
            formatted_rows.append("|" + "|".join(filled) + "|")
        else:
            # Left-align the text and add a space on both sides of each cell.
            padded = [
                cell.ljust(width) for cell, width in zip(row, widths, strict=True)
            ]
            formatted_rows.append("| " + " | ".join(padded) + " |")
    return "\n".join(formatted_rows), end


def process_documentation(lines: list[str]) -> None:
    """Print documentation with aligned tables and configuration headings."""
    lines = [line.rstrip("\r\n") for line in lines]
    skipping_base_url = False
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1

        if skipping_base_url:
            # Base URL is a level-two section. The next level-one or level-two
            # heading ends it and reaches the normal heading handling below.
            heading = HEADING.match(line)
            if heading is None or len(heading[1]) > 2:
                continue
            skipping_base_url = False

        if line == "# 🛠️ APIs":
            continue
        if line == "## 🌍 Base URL":
            skipping_base_url = True
        elif line == "# 📋 Components":
            print("# 📋 Configuration schema")
        elif line.startswith("|"):
            # Start at the current row. The formatter returns the index of
            # the first line after the table so processing resumes there.
            table, index = align_markdown_table(lines, index - 1)
            print(table)
        else:
            print(line)


if __name__ == "__main__":
    process_documentation(list(fileinput.input()))
