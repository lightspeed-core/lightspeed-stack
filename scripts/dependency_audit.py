"""
Tool to provide dependency audit.

usage: dependency_audit.py [-h] [--project-path PROJECT_PATH] [--format {json,html,svg}] [--output-dir OUTPUT_DIR]
                           [--log-level {DEBUG,INFO,WARNING,ERROR}]

Audit the project's declared dependencies

options:
  -h, --help            show this help message and exit
  --project-path PROJECT_PATH
                        path to pyproject.toml file with dependencies to be analyzed
  --format {json,html,svg}
                        output format (default json)
  --output-dir OUTPUT_DIR
                        directory for SVG charts (default charts)
  --log-level {DEBUG,INFO,WARNING,ERROR}
                        logging verbosity on stderr (default INFO)
"""

import argparse
import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> None:
    """Run the dependency audit and emit JSON, HTML, or SVG charts."""
    parser = argparse.ArgumentParser(
        description="Audit the project's declared dependencies"
    )
    parser.add_argument(
        "--project-path",
        type=Path,
        default=Path("."),
        help="path to pyproject.toml file with dependencies to be analyzed",
    )
    parser.add_argument(
        "--format",
        choices=("json", "html", "svg"),
        default="json",
        help="output format (default json)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("charts"),
        help="directory for SVG charts (default charts)",
    )
    parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default="INFO",
        help="logging verbosity on stderr (default INFO)",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=args.log_level, format="%(asctime)s %(levelname)s %(message)s"
    )
    if args.format == "svg":
        print("TODO: write SVG charts")
    elif args.format == "html":
        print("TODO: render HTML")
    else:
        print("TODO: JSON dump")


if __name__ == "__main__":
    main()
