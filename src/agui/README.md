# List of source files stored in `src/agui` directory

## [__init__.py](__init__.py)

AG-UI (Agent-User Interaction) protocol integration for Lightspeed Core Stack.

## [adapter.py](adapter.py)

AG-UI adapter that accepts tool results for tool calls in stored history.

## [errors.py](errors.py)

Errors raised while resolving AG-UI server-mode runs.

## [run_completion.py](run_completion.py)

Work done after an AG-UI agent run ends (token accounting and persistence).

## [run_resolution.py](run_resolution.py)

Resolve conversation ids and history for AG-UI server-mode runs.

## [run_stream.py](run_stream.py)

Start AG-UI agent runs and record their results when they complete or are cancelled.

## [utils.py](utils.py)

Helpers shared by the AG-UI run modules.

