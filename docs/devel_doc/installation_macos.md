# Lightspeed Core Stack installation on macOS

## Prerequisites

- brew
- git
- Python 3.12, 3.13, or 3.14, as defined by `pyproject.toml`
- pip

## Installation steps

1. `brew install uv`
1. `uv --version` -- should return no error
1. Clone the repo with submodules:
`git clone --recursive https://github.com/lightspeed-core/lightspeed-stack`
1. `cd lightspeed-stack`
1. `uv sync --group dev --group ogxlibdev`
1. (Optional) If you plan to use OpenTelemetry tracing with in-process PII redaction:
   `uv run python -m spacy download en_core_web_lg`
