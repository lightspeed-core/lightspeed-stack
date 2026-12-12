# List of source files stored in `src/responses` directory

## [__init__.py](__init__.py)

Responses API contract models owned by Lightspeed Core Stack.

## [models/](models/README.md)

Responses API item, tool, envelope, and streaming event models.

## [prompt/](prompt/README.md)

Map OpenResponses input onto a Pydantic AI user prompt.

## [projector/](projector/README.md)

Project agent runs into OpenResponses stream events and response bodies.

## [handler/](handler/README.md)

Responses adapter: map an OpenResponses request onto a per-request agent run
and project ``run_stream_events`` into SSE or a buffered response body.
Not mounted; see ``app.endpoints.responses_loop``.

## [handler/splunk.py](handler/splunk.py)

Splunk telemetry for the agent-loop Responses handler. Uses
``PreparedResponsesRun``; the OGX endpoint keeps
``observability.responses_telemetry``.
