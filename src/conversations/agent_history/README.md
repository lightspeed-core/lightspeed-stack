# List of source files stored in `src/conversations/agent_history` directory

## [__init__.py](__init__.py)

Agent step persistence store for Pydantic AI harness.

## [history.py](history.py)

Load saved agent messages from the step store.

## [ids.py](ids.py)

Public ids for conversations, agent runs, and display turn items.

## [models.py](models.py)

Data for resolving the next agent run.

## [service.py](service.py)

Process-local harness step store lifecycle for PAI agent history.

## [step_persistence.py](step_persistence.py)

StepPersistence that also saves runs paused on deferred tool calls.

