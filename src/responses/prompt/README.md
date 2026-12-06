# Responses prompt translation

Maps Responses API input into agent run prompts, message history, and deferred
tool results.

## [__init__.py](__init__.py)

Public entry points for prompt translation.

## [content.py](content.py)

Map Responses message content to agent user prompt shapes.

## [deferred.py](deferred.py)

Map client function tool outputs for deferred agent resume.

## [function_output.py](function_output.py)

Map client tool output status to agent tool outcomes.

## [from_input.py](from_input.py)

Build agent run input from Responses request input.

## [knowledge.py](knowledge.py)

Map OpenResponses file search results into agent knowledge tool returns.

## [messages.py](messages.py)

Map Responses input items to agent message history.

## [types.py](types.py)

Shared types for agent run arguments.