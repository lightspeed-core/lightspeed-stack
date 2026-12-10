"""Regression tests for the OpenAPI documentation filter."""

import sys
from io import StringIO
from pathlib import Path

import pytest

from scripts.fix_openapi_doc import main, process_documentation


class TestFixOpenapiDoc:
    """Tests for the OpenAPI Markdown transformation and its input handling."""

    def assert_filter(
        self, capsys: pytest.CaptureFixture[str], source: str, expected: str
    ) -> None:
        """Check the filter's output for Markdown lines with their original endings."""
        lines = list(StringIO(source, newline=""))
        process_documentation(lines)
        assert capsys.readouterr() == (expected, "")

    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            ("", ""),
            ("\n", "\n"),
            ("last line", "last line\n"),
            ("first\n\nlast\n", "first\n\nlast\n"),
            ("first\r\nlast\r\n", "first\nlast\n"),
            (
                "  indented\t \nUnicode: λ 日本語\n",
                "  indented\t \nUnicode: λ 日本語\n",
            ),
        ],
    )
    def test_plain_text_and_line_boundaries(
        self, source: str, expected: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Plain text should pass through unchanged, with normalized line endings."""
        self.assert_filter(capsys, source, expected)

    def test_only_exact_examples_heading_is_removed(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Remove only exact 'Examples' headings, not similar lines."""
        self.assert_filter(
            capsys,
            "Examples\nExamples of use\n Examples\nExamples \nexamples\nExamples",
            "Examples of use\n Examples\nExamples \nexamples\n",
        )

    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            ("```json\n```\n", ""),
            ('before\n```json\n{\n  "key": 1\n}\n```\nafter\n', "before\nafter\n"),
            ("```json\n{}\n``` \t\nafter", "after\n"),
            ("```json\n{}\n```\nmiddle\n```json\n[]\n```", "middle\n"),
            ("before\n```json\nunterminated", "before\n"),
            ("```json", ""),
            ("```json\n```python\nExamples\n |\n```\nafter\n", "after\n"),
        ],
    )
    def test_json_blocks_are_removed(
        self, source: str, expected: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Strip JSON code blocks and their contents from the output."""
        self.assert_filter(capsys, source, expected)

    def test_python_and_text_blocks_preserve_filter_markers(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Python and text blocks should preserve embedded filter markers verbatim."""
        for language in ("python", "text"):
            for closing in ("```\n", "``` \t\n", ""):
                block = (
                    f"```{language}\nExamples\n```json\n"
                    '{"example": true}\n| row\n |\n' + closing
                )
                self.assert_filter(capsys, block, block)

    def test_filtering_resumes_after_protected_code(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Filtering should resume after exiting a protected code block."""
        for language in ("python", "text"):
            self.assert_filter(
                capsys,
                f"```{language}\nExamples\n``` \t\n"
                "Examples\n```json\n{}\n```\n| row\n |\nend\n",
                f"```{language}\nExamples\n``` \t\n| row |\nend\n",
            )

    def test_unmatched_closing_fence_is_preserved(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """An unmatched closing fence should be left unchanged."""
        source = "before\n``` \t\nafter\n"
        self.assert_filter(capsys, source, source)

    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            ("| row\n |\nafter\n", "| row |\nafter\n"),
            ("| row\n |", "| row |\n"),
            ("| row\r\n |\r\n", "| row |\n"),
            ("| first\n |\n| second\n |\n", "| first |\n| second |\n"),
            ("| row\n |\n |\nafter\n", "| row |\nafter\n"),
            ("| complete |\nlast", "| complete |\nlast\n"),
        ],
    )
    def test_table_continuations(
        self, source: str, expected: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Table continuation lines should be merged into the preceding row."""
        self.assert_filter(capsys, source, expected)

    @pytest.mark.parametrize(
        "continuation",
        ["|", "  |", " | ", "\t|", " | extra"],
    )
    def test_near_match_continuations_are_preserved(
        self, continuation: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Near-matching lines should not be treated as table continuations."""
        source = f"| row\n{continuation}\nend\n"
        self.assert_filter(capsys, source, source)

    def test_multiple_input_files_are_processed_as_one_stream(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Multiple input files should be concatenated and processed as a single stream."""
        first = tmp_path / "first.md"
        second = tmp_path / "second.md"
        first.write_text("before\n```json\n{}\n", encoding="utf-8")
        second.write_text("```\n| row\n |\n", encoding="utf-8")
        monkeypatch.setattr(
            sys, "argv", ["fix_openapi_doc.py", str(first), str(second)]
        )

        main()

        assert capsys.readouterr() == ("before\n| row |\n", "")

    def test_explicit_stdin_filename(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A literal '-' argument should be treated as standard input."""
        monkeypatch.setattr(sys, "argv", ["fix_openapi_doc.py", "-"])
        monkeypatch.setattr(sys, "stdin", StringIO("Examples\nkept\n"))

        main()

        assert capsys.readouterr() == ("kept\n", "")


# tests can be started directly from this script, if needed
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
