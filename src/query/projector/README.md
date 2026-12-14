# List of source files stored in `src/query/projector` directory

## [__init__.py](__init__.py)

Projectors that turn a pydantic-ai agent run into the query endpoints' contracts.

## [event_stream.py](event_stream.py)

The streaming-query projector: pydantic-ai run events to today's SSE (LCORE-4724).

## [result.py](result.py)

The query result projector: a pydantic-ai agent run to the ``/v1/query`` turn (LCORE-4725).

