# List of source files stored in `src/app/endpoints` directory

## [__init__.py](__init__.py)

Implementation of all endpoints.

## [a2a.py](a2a.py)

Handler for A2A (Agent-to-Agent) protocol endpoints using Responses API.

## [a2a_openapi.py](a2a_openapi.py)

OpenAPI-only metadata for A2A JSON-RPC routes.

## [authorized.py](authorized.py)

Handler for REST API call to authorized endpoint.

## [config.py](config.py)

Handler for REST API call to retrieve service configuration.

## [conversations_v2.py](conversations_v2.py)

Handler for REST API calls to manage conversation history.

## [conversations_v3.py](conversations_v3.py)

Handler for REST API calls to manage agentic display-history conversations.

## [feedback.py](feedback.py)

Handler for REST API endpoint for user feedback.

## [health.py](health.py)

Handlers for health REST API endpoints.

## [info.py](info.py)

Handler for REST API call to provide info.

## [local_prompts.py](local_prompts.py)

Handler for REST API calls to manage locally stored prompt templates.

## [mcp_auth.py](mcp_auth.py)

Handler for REST API calls related to MCP server authentication.

## [mcp_servers.py](mcp_servers.py)

Handler for REST API calls to dynamically manage MCP servers.

## [metrics.py](metrics.py)

Handler for REST API call to provide metrics.

## [models.py](models.py)

Handler for REST API call to list available models.

## [models_registry.py](models_registry.py)

Handler for listing cached inference catalog models from ProviderRegistry.

## [query.py](query.py)

Handler for REST API call to provide answer to query using Response API.

## [query_loop.py](query_loop.py)

Query endpoint using the agent loop.

## [rags_v1.py](rags_v1.py)

Handler for REST API calls to list and retrieve available RAGs.

## [responses.py](responses.py)

Handler for REST API call to provide answer using Responses API (LCORE specification).

## [responses_loop.py](responses_loop.py)

Responses endpoint using the agent loop.

## [rlsapi_v1.py](rlsapi_v1.py)

Handler for RHEL Lightspeed rlsapi v1 REST API endpoints.

## [root.py](root.py)

Handler for the / endpoint.

## [saved_prompts.py](saved_prompts.py)

Handler for REST API calls to manage saved prompts.

## [shields.py](shields.py)

Handler for REST API call to list available shields.

## [skills.py](skills.py)

Handler for REST API call to list loaded agent skills.

## [stream_interrupt.py](stream_interrupt.py)

Endpoint for interrupting in-progress streaming query requests.

## [streaming_query.py](streaming_query.py)

Streaming query handler using Responses API.

## [streaming_query_loop.py](streaming_query_loop.py)

Streaming query endpoint using the agent loop.

## [tools.py](tools.py)

Handler for REST API call to list available tools from MCP servers.

## [vector_stores.py](vector_stores.py)

Handler for REST API calls to manage vector stores and files.

