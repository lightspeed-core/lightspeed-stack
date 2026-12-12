# Responses adapter

Map an OpenResponses request onto a per-request agent run and project
``run_stream_events`` into SSE or a buffered response body. Not mounted; see
``app.endpoints.responses_loop``.

## [dispatch.py](dispatch.py)

Public entry point ``handle_responses``.

## [types.py](types.py)

Resolved request state carried through prepare, execute, and finalize.
``PreparedResponsesRun`` extends the shared ``PreparedRun`` handle.

## [prepare.py](prepare.py)

Product steps before the agent run: auth, quota, continuation, settings.

## [envelope.py](envelope.py)

OpenResponses envelope and projector policy for the live response object.

## [execute.py](execute.py)

Product callables for the shared agent execution flow; streaming and
non-streaming both use ``run_agent`` / ``stream_agent_run``.

## [finalize.py](finalize.py)

Display-history persistence, telemetry, and tracing after the agent run.

## [splunk.py](splunk.py)

Splunk telemetry for the agent-loop Responses handler. Uses
``PreparedResponsesRun``; the OGX endpoint keeps
``observability.responses_telemetry``.
