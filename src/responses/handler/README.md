# List of source files stored in `src/responses/handler` directory

## [__init__.py](__init__.py)

Responses adapter: map OpenResponses requests onto an agent run.

## [dispatch.py](dispatch.py)

Public entry point for the Responses agent-loop adapter.

## [envelope.py](envelope.py)

OpenResponses envelope and projector policy for a prepared run.

## [execute.py](execute.py)

Run a prepared Responses request through the shared agent execution flow.

## [finalize.py](finalize.py)

Post-run persistence and span cleanup for a Responses request.

## [outcome.py](outcome.py)

Success and failure telemetry hooks for a Responses agent run.

## [prepare.py](prepare.py)

Pre-run product steps and agent settings for a Responses request.

## [splunk.py](splunk.py)

Splunk telemetry for the agent-loop Responses handler.

## [types.py](types.py)

Resolved request state for an agent-loop Responses run.

