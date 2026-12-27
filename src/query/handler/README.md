# List of source files stored in `src/query/handler` directory

## [__init__.py](__init__.py)

Query adapter: map ``/v1/query`` and ``/v1/streaming_query`` onto an agent run.

## [common.py](common.py)

Shared agent-run helpers for query and streaming_query handlers.

## [dispatch.py](dispatch.py)

Public entry point for the query agent-loop adapter.

## [finalize.py](finalize.py)

Post-run persistence and span cleanup for a query request.

## [outcome.py](outcome.py)

Success and failure hooks for a query agent run.

## [prepare.py](prepare.py)

Validate query requests and assemble state before an agent run.

## [query.py](query.py)

``/v1/query`` agent run: non-streaming execution.

## [streaming.py](streaming.py)

``/v1/streaming_query`` agent run: SSE execution and stream interrupts.

## [types.py](types.py)

Resolved request state for a query agent run.

