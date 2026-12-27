# List of source files stored in `src/agent/execution` directory

## [__init__.py](__init__.py)

Execute prepared agent requests from native events through projection and finalize.

## [accumulator.py](accumulator.py)

Per-turn mutable state filled during observe and read at persist.

## [execute.py](execute.py)

Generic non-streaming and streaming agent run flows.

## [lifecycle.py](lifecycle.py)

Agent construction and inference span handles.

## [observe.py](observe.py)

Fill the turn accumulator from native agent events and charge quota.

## [persist.py](persist.py)

Persist stored turns and agentic display history after agent runs.

## [prepared.py](prepared.py)

Prepared request and in-flight agent run handles.

## [projector.py](projector.py)

Product projector interface over native agent events.

## [quota.py](quota.py)

Quota charging for agent runs.

## [stream.py](stream.py)

Native pydantic-ai event streaming for an in-flight agent run.

## [topic_summary.py](topic_summary.py)

Generate optional conversation titles after agent runs.

## [turn_summary.py](turn_summary.py)

Build a turn summary from a completed or cancelled agent run.

