#!/usr/bin/env python3

"""Filter generated OpenAPI Markdown from stdin or files and write it to stdout.

Remove exact Examples headings and JSON fences with their contents, preserve
Python and text code blocks, and join table row continuation lines.
"""

import fileinput
from typing import Final

TABLE_ROW_CONTINUATION_LINE: Final = " |"


def process_documentation(lines: list[str]) -> None:
    """Print Markdown with generated examples removed and table rows joined."""
    in_json = False
    in_code = False
    consumed_line = None

    for index, line in enumerate(lines):
        current_line = line.rstrip("\r\n")

        if in_code:
            print(current_line)
            if current_line.rstrip(" \t") == "```":
                in_code = False
            continue

        if not in_json and current_line in ("```text", "```python"):
            in_code = True
            print(current_line)
            continue

        if current_line == "Examples":
            continue
        if current_line == "```json":
            in_json = True
            continue
        if current_line.rstrip(" \t") == "```" and in_json:
            in_json = False
            continue
        if in_json:
            continue

        # imite check
        if index == len(lines) - 1:
            if index != consumed_line:
                print(current_line)
            break

        # the next line must exists -> read it
        next_line = lines[index + 1].rstrip("\r\n")

        # skip the continuation line as it was used already
        # during previous line processing
        if current_line == TABLE_ROW_CONTINUATION_LINE:
            continue

        # check if table row continuation line is present
        if next_line == TABLE_ROW_CONTINUATION_LINE:
            print(current_line + TABLE_ROW_CONTINUATION_LINE)
            consumed_line = index + 1
        else:
            print(current_line)


def main() -> None:
    """Read Markdown from standard input or the filenames on the command line."""
    with fileinput.FileInput() as source:
        process_documentation(list(source))


if __name__ == "__main__":
    main()
