# List of source files stored in `src/responses/projector` directory

## [__init__.py](__init__.py)

Project agent runs into OpenResponses stream events and response bodies.

## [classify.py](classify.py)

Map agent tool names to OpenResponses tool item kinds.

## [event_stream.py](event_stream.py)

Project Pydantic AI agent stream events into OpenResponses events.

## [filtering.py](filtering.py)

Identify server-managed tool items that the projector may omit.

## [knowledge.py](knowledge.py)

Map knowledge search tool results to file_search_call fields.

## [payload.py](payload.py)

Serialize tool arguments, usage, and ids for OpenResponses output.

## [policy.py](policy.py)

Per-run settings for OpenResponses event projection.

## [refusal.py](refusal.py)

OpenResponses stream events for policy refusals.

## [run_status.py](run_status.py)

Map agent run completion to OpenResponses response status.

## [sequence.py](sequence.py)

Monotonic sequence numbers for OpenResponses stream events.

## [tracker.py](tracker.py)

In-flight handles for items being built on the live response envelope.

