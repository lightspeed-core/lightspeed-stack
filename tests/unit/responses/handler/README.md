# List of source files stored in `tests/unit/responses/handler` directory

## [__init__.py](__init__.py)

Unit tests for the Responses agent-loop handler.

## [helpers.py](helpers.py)

Shared request, PreparedResponsesRun, and response envelope builders.

## [test_dispatch.py](test_dispatch.py)

Tests for handle_responses streaming vs non-streaming routing.

## [test_envelope.py](test_envelope.py)

Tests for response envelope tools, instructions, and projector policy.

## [test_execute.py](test_execute.py)

Tests for stream kwargs, SSE trailer, and runner entry points.

## [test_finalize.py](test_finalize.py)

Tests for topic summary, turn persistence, and post-run finalize.

## [test_outcome.py](test_outcome.py)

Tests for success and failure telemetry hooks.

## [test_splunk.py](test_splunk.py)

Tests for completed, shield-blocked, and error Splunk dispatch.

## [test_prepare.py](test_prepare.py)

Tests for prepare helpers and prepare_run assembly.
