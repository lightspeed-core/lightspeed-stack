# Lightspeed Core Stack




---

# 📋 Configuration schema



## A2AStateConfiguration


A2A protocol persistent state configuration.

Configures how A2A task state and context-to-conversation mappings are
stored. For multi-worker deployments, use SQLite or PostgreSQL to ensure
state is shared across all workers.

If no configuration is provided, in-memory storage is used (default).
This is suitable for single-worker deployments but state will be lost
on restarts and not shared across workers.

Attributes:
    sqlite: SQLite database configuration for A2A state storage.
    postgres: PostgreSQL database configuration for A2A state storage.


| Field    | Type | Description                                              |
|----------|------|----------------------------------------------------------|
| sqlite   |      | SQLite database configuration for A2A state storage.     |
| postgres |      | PostgreSQL database configuration for A2A state storage. |


## APIKeyTokenConfiguration


API Key Token configuration.


| Field   | Type   | Description                                        |
|---------|--------|----------------------------------------------------|
| api_key | string | API key that clients must present to authenticate. |


## AccessRule


Rule defining what actions a role can perform.


| Field   | Type   | Description                   |
|---------|--------|-------------------------------|
| role    | string | Name of the role              |
| actions | array  | Allowed actions for this role |


## Action


Available actions in the system.

Note: this is not a real model, just an enumeration of all action names.




## AgentStepPersistenceNoopConfiguration


Agent step persistence disabled (no harness store).


| Field | Type   | Description                         |
|-------|--------|-------------------------------------|
| type  | string | Disable persistence of agent steps. |


## AgentStepPersistenceSqliteConfiguration


SQLite-backed harness step store.


| Field  | Type   | Description                               |
|--------|--------|-------------------------------------------|
| type   | string | Persist agent steps in a SQLite database. |
| sqlite |        | SQLite file for harness step persistence. |


## AllowedModel


Configuration for an allowed inference model.

Accepts string IDs or dictionaries. String IDs populate both `name` and
`provider_model_id`; dictionary inputs default `name` to `provider_model_id`.


| Field             | Type   | Description                                                                                                       |
|-------------------|--------|-------------------------------------------------------------------------------------------------------------------|
| name              | string | Model name exposed by Lightspeed.                                                                                 |
| provider_model_id | string | Model identifier expected by the inference provider.                                                              |
| model_type        | string | Optional capability override (llm, embedding, or rerank).                                                         |
| metadata          | object | Optional catalog metadata. context_window: the model's context window in tokens, used by conversation compaction. |


## ApprovalFilter


Granular approval control for specific MCP tools.

Attributes:
    always: Tool names that always require human approval before execution.
    never: Tool names that never require approval (pre-approved).


| Field  | Type  | Description                                           |
|--------|-------|-------------------------------------------------------|
| always | array | List of tool names that always require human approval |
| never  | array | List of tool names that never require approval        |


## ApprovalsConfiguration


Configuration for human-in-the-loop approvals.

Attributes:
    approval_timeout_seconds: How long approval requests remain pending
        before expiring.
    approval_retention_days: How long to retain decided approvals for audit
        purposes before cleanup.


| Field                    | Type    | Description                                     |
|--------------------------|---------|-------------------------------------------------|
| approval_timeout_seconds | integer | Seconds before pending approval requests expire |
| approval_retention_days  | integer | Days to retain decided approvals before cleanup |


## AuthenticationConfiguration


Authentication configuration.


| Field                  | Type    | Description                                                               |
|------------------------|---------|---------------------------------------------------------------------------|
| module                 | string  | Authentication module used to verify incoming requests.                   |
| skip_tls_verification  | boolean | Skip TLS certificate verification for Kubernetes authentication requests. |
| skip_for_health_probes | boolean | Skip authorization for readiness and liveness probes                      |
| skip_for_metrics       | boolean | Skip authorization for the /metrics endpoint                              |
| k8s_cluster_api        | string  | URL of the Kubernetes API server used for authentication.                 |
| k8s_ca_cert_path       | string  | Path to the CA certificate used to verify the Kubernetes API server.      |
| jwk_config             |         | Settings for JWT authentication using JSON Web Keys.                      |
| api_key_config         |         | Settings for API key token authentication.                                |
| rh_identity_config     |         | Settings for Red Hat Identity header authentication.                      |
| trusted_proxy_config   |         | Settings for authentication through a trusted proxy.                      |


## AuthorizationConfiguration


Authorization configuration.


| Field        | Type  | Description                         |
|--------------|-------|-------------------------------------|
| access_rules | array | Rules for role-based access control |


## AzureEntraIdConfiguration


Microsoft Entra ID authentication attributes for Azure.


| Field         | Type   | Description                                                                                          |
|---------------|--------|------------------------------------------------------------------------------------------------------|
| tenant_id     | string | Microsoft Entra tenant ID used to request access tokens.                                             |
| client_id     | string | Application client ID used to authenticate with Microsoft Entra ID.                                  |
| client_secret | string | Application client secret used to authenticate with Microsoft Entra ID.                              |
| scope         | string | Azure Cognitive Services scope for token requests. Override only if using a different Azure service. |


## AzureInferenceProviderConfig


Connection settings for an Azure OpenAI inference provider.


| Field       | Type   | Description                                                                                                    |
|-------------|--------|----------------------------------------------------------------------------------------------------------------|
| base_url    | string | Azure OpenAI endpoint URL for inference requests.                                                              |
| api_key     | string | API key used to authenticate requests to Azure OpenAI.                                                         |
| api_version | string | Azure OpenAI API version used for requests.                                                                    |
| entra_id    |        | Preferred Entra ID auth for this provider. Takes precedence over the legacy top-level Azure Entra ID settings. |


## AzureInferenceProviderEntry


Azure OpenAI inference provider.


| Field                | Type    | Description                                                   |
|----------------------|---------|---------------------------------------------------------------|
| id                   | string  | Identifier for this inference provider instance.              |
| skip_model_discovery | boolean | Disable automatic model discovery for this provider.          |
| allowed_models       | array   | Models explicitly made available through this provider.       |
| model_profiles_path  | string  | Path to the file containing model profiles for this provider. |
| api_key_env          | string  | Deprecated: prefer config.api_key with ${env.VAR}.            |
| extra                | object  | Deprecated escape hatch for unmodeled provider knobs.         |
| type                 | string  | Azure OpenAI remote inference provider.                       |
| config               |         | Endpoint, API key or Entra ID, and API version.               |


## BedrockInferenceProviderConfig


Connection settings for an AWS Bedrock inference provider.


| Field        | Type   | Description                                                    |
|--------------|--------|----------------------------------------------------------------|
| region       | string | AWS region used for Bedrock requests.                          |
| profile_name | string | AWS credentials profile used to authenticate Bedrock requests. |
| api_key      | string | Optional Bedrock bearer token (alternative to SigV4).          |


## BedrockInferenceProviderEntry


AWS Bedrock inference provider.


| Field                | Type    | Description                                                   |
|----------------------|---------|---------------------------------------------------------------|
| id                   | string  | Identifier for this inference provider instance.              |
| skip_model_discovery | boolean | Disable automatic model discovery for this provider.          |
| allowed_models       | array   | Models explicitly made available through this provider.       |
| model_profiles_path  | string  | Path to the file containing model profiles for this provider. |
| api_key_env          | string  | Deprecated: prefer config.api_key with ${env.VAR}.            |
| extra                | object  | Deprecated escape hatch for unmodeled provider knobs.         |
| type                 | string  | AWS Bedrock remote inference provider.                        |
| config               |         | AWS region, optional profile, and optional bearer token.      |


## ByokConfiguration


BYOK (Bring Your Own Knowledge) configuration.


| Field      | Type    | Description                                                     |
|------------|---------|-----------------------------------------------------------------|
| max_chunks | integer | Maximum total number of chunks returned across all BYOK stores. |
| stores     | array   | List of BYOK RAG store configurations.                          |


## CORSConfiguration


CORS configuration.

CORS or 'Cross-Origin Resource Sharing' refers to the situations when a
frontend running in a browser has JavaScript code that communicates with a
backend, and the backend is in a different 'origin' than the frontend.

Useful resources:

  - [CORS in FastAPI](https://fastapi.tiangolo.com/tutorial/cors/)
  - [Wikipedia article](https://en.wikipedia.org/wiki/Cross-origin_resource_sharing)
  - [What is CORS?](https://dev.to/akshay_chauhan/what-is-cors-explained-8f1)


| Field             | Type    | Description                                                                                                                                                                                                                                    |
|-------------------|---------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| allow_origins     | array   | A list of origins allowed for cross-origin requests. An origin is the combination of protocol (http, https), domain (myapp.com, localhost, localhost.tiangolo.com), and port (80, 443, 8080). Use ['*'] to allow all origins.                  |
| allow_credentials | boolean | Indicate that cookies should be supported for cross-origin requests                                                                                                                                                                            |
| allow_methods     | array   | A list of HTTP methods that should be allowed for cross-origin requests. You can use ['*'] to allow all standard methods.                                                                                                                      |
| allow_headers     | array   | A list of HTTP request headers that should be supported for cross-origin requests. You can use ['*'] to allow all headers. The Accept, Accept-Language, Content-Language and Content-Type headers are always allowed for simple CORS requests. |


## CompactionConfiguration


Configuration for conversation history compaction.

Compaction summarizes older conversation turns when their estimated
token count approaches the context window limit, keeping the
conversation usable instead of failing with HTTP 413. The
configuration here controls when compaction triggers and how much
recent context is preserved verbatim.

Attributes:
    enabled: Master switch. When False, compaction never triggers
        and other fields are inert.
    threshold_ratio: Trigger compaction when estimated input tokens
        exceed this fraction of the model's context window
        (clamped to 0.0..1.0).
    token_floor: Minimum estimated token count before compaction
        can trigger, regardless of threshold_ratio. Prevents
        triggering on very small context windows.
    buffer_turns: Initial number of recent turns to keep verbatim.
        The runtime applies a degrading guard — if these turns
        exceed the available budget, it reduces buffer_turns by
        one repeatedly until the budget fits, down to zero.
    buffer_max_ratio: Hard cap on the fraction of the context
        window the buffer zone may occupy, regardless of
        buffer_turns.
    summary_prompt: Optional prompt template for summarizing older
        turns in the Pydantic AI compaction. It must contain the
        ``{messages}`` placeholder and no other replacement field;
        when unset, the default prompt is used.


| Field            | Type    | Description                                                                                                                                                                                                                                                                 |
|------------------|---------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| enabled          | boolean | When true, older conversation turns are summarized when estimated tokens approach the context window limit.                                                                                                                                                                 |
| threshold_ratio  | number  | Trigger compaction when estimated tokens exceed this fraction of the model's context window (0.0-1.0).                                                                                                                                                                      |
| token_floor      | integer | Minimum token count before compaction can trigger. Prevents triggering on very small context windows.                                                                                                                                                                       |
| buffer_turns     | integer | Number of recent turns to keep verbatim.                                                                                                                                                                                                                                    |
| buffer_max_ratio | number  | Maximum fraction of context window the buffer zone can occupy, regardless of buffer_turns.                                                                                                                                                                                  |
| summary_prompt   | string  | Prompt template for summarizing older turns in the Pydantic AI compaction. The conversation transcript replaces the {messages} placeholder, which is required; no other replacement field is allowed, so double any literal braces. When unset, the default prompt is used. |


## Configuration


Global service configuration.


| Field                  | Type   | Description                                                                                                                                                                                                                                                                                                                                                                                  |
|------------------------|--------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| name                   | string | Name of the service. That value will be used in REST API endpoints.                                                                                                                                                                                                                                                                                                                          |
| config_format_version  | string | Optional explicit marker of the configuration format. When set, it must agree with the shape detected from the configuration body: 'unified' requires a synthesis input (a non-empty inference.providers, a non-empty vector_store.providers, or an ogx.config block), 'legacy' requires no synthesis input. Reserved as the lever for a future breaking change of the unified schema (R11). |
| service                |        | This section contains Lightspeed Core Stack service configuration.                                                                                                                                                                                                                                                                                                                           |
| ogx                    |        | This section contains OGX configuration. Lightspeed Core Stack service can call OGX in library mode or in server mode.                                                                                                                                                                                                                                                                       |
| user_data_collection   |        | This section contains configuration for subsystem that collects user data(transcription history and feedbacks).                                                                                                                                                                                                                                                                              |
| database               |        | Configuration for database to store conversation IDs and other runtime data                                                                                                                                                                                                                                                                                                                  |
| mcp_servers            | array  | MCP (Model Context Protocol) servers provide tools and capabilities to the AI agents. These are configured in this section. Only MCP servers defined in the lightspeed-stack.yaml configuration are available to the agents. Tools configured in the OGX run.yaml are not accessible to lightspeed-core agents.                                                                              |
| authentication         |        | Authentication configuration                                                                                                                                                                                                                                                                                                                                                                 |
| authorization          |        | Lightspeed Core Stack implements a modular authentication and authorization system with multiple authentication methods. Authorization is configurable through role-based access control. Authentication is handled through selectable modules configured via the module field in the authentication configuration.                                                                          |
| customization          |        | It is possible to customize Lightspeed Core Stack via this section. System prompt can be customized and also different parts of the service can be replaced by custom Python modules.                                                                                                                                                                                                        |
| inference              |        | One LLM provider and one its model might be selected as default ones. When no provider+model pair is specified in REST API calls (query endpoints), the default provider and model are used.                                                                                                                                                                                                 |
| conversation_cache     |        |                                                                                                                                                                                                                                                                                                                                                                                              |
| agent_step_persistence |        | Pydantic AI harness StepPersistence storage for agent run history.                                                                                                                                                                                                                                                                                                                           |
| compaction             |        | Controls when conversation history is summarized to keep the model's input below the context window limit. Disabled by default — when disabled, requests that exceed the window continue to surface as HTTP 413.                                                                                                                                                                             |
| approvals              |        | Settings for human-in-the-loop approval of MCP tool invocations                                                                                                                                                                                                                                                                                                                              |
| vector_store           |        | Dynamic vector-store provider capacity for runtime POST /v1/vector-stores creates. Not the same as rag.byok.stores (static registered corpora). When providers is non-empty, default_provider is required and must match one of providers[].id. Applied in unified synthesis only.                                                                                                           |
| a2a_state              |        | Configuration for A2A protocol persistent state storage.                                                                                                                                                                                                                                                                                                                                     |
| quota_handlers         |        | Quota handlers configuration                                                                                                                                                                                                                                                                                                                                                                 |
| azure_entra_id         |        | Legacy Microsoft Entra ID settings for Azure OpenAI authentication.                                                                                                                                                                                                                                                                                                                          |
| rlsapi_v1              |        | Configuration for the rlsapi v1 /infer endpoint used by the RHEL Lightspeed Command Line Assistant (CLA).                                                                                                                                                                                                                                                                                    |
| splunk                 |        | Splunk HEC configuration for sending telemetry events.                                                                                                                                                                                                                                                                                                                                       |
| observability          |        | OpenTelemetry and observability configuration collected from OTEL_* environment variables.                                                                                                                                                                                                                                                                                                   |
| deployment_environment | string | Deployment environment name (e.g., 'development', 'staging', 'production'). Used in telemetry events.                                                                                                                                                                                                                                                                                        |
| rag                    |        | Unified RAG configuration: BYOK stores, OKP provider, and retrieval strategies (inline and tool-based).                                                                                                                                                                                                                                                                                      |
| skills                 |        | Agent skills configuration. Specifies paths to skill directories.                                                                                                                                                                                                                                                                                                                            |
| saved_prompts          |        | Configuration for saved prompts feature limits including maximum prompts per user, display name length, and content length.                                                                                                                                                                                                                                                                  |
| shields                | array  | List of pydantic-ai-lightspeed agent guardrail shields (question validity and PII redaction). Each entry has a unique 'name', a 'provider_id' ('question_validity' or 'redaction'), and a type-specific 'config'.                                                                                                                                                                            |


## ConversationHistoryConfiguration


Conversation history configuration.


| Field    | Type   | Description                                                      |
|----------|--------|------------------------------------------------------------------|
| type     | string | Type of database where the conversation history is to be stored. |
| memory   |        | In-memory cache configuration                                    |
| sqlite   |        | SQLite database configuration                                    |
| postgres |        | PostgreSQL database configuration                                |


## CustomProfile


Custom profile customization for prompts and validation.


| Field   | Type   | Description                                       |
|---------|--------|---------------------------------------------------|
| path    | string | Path to Python modules containing custom profile. |
| prompts | object | Dictionary containing map of system prompts       |


## Customization


Service customization.


| Field                       | Type    | Description                                                                     |
|-----------------------------|---------|---------------------------------------------------------------------------------|
| profile_path                | string  | Path to the service customization profile.                                      |
| disable_query_system_prompt | boolean | Reject custom system prompts in query requests.                                 |
| disable_shield_ids_override | boolean | Reject shield ID overrides in query requests.                                   |
| system_prompt_path          | string  | Path to the file containing the service system prompt.                          |
| system_prompt               | string  | System prompt text configured for the service.                                  |
| agent_card_path             | string  | Path to the file containing the A2A agent card.                                 |
| agent_card_config           | object  | A2A agent card configuration loaded from the agent card file.                   |
| custom_profile              |         | Service customization profile loaded from the configured path.                  |
| responses_request_max_size  | integer | Maximum character length for the serialized /v1/response responses request body |


## DatabaseConfiguration


Database configuration.


| Field    | Type | Description                       |
|----------|------|-----------------------------------|
| sqlite   |      | SQLite database configuration     |
| postgres |      | PostgreSQL database configuration |


## FaissVectorStoreProvider


Dynamic FAISS vector-store provider (runtime create capacity).


| Field               | Type    | Description                                                                                   |
|---------------------|---------|-----------------------------------------------------------------------------------------------|
| id                  | string  | OGX vector_io provider_id. Surrounding whitespace is stripped before validation and emission. |
| embedding_model     | string  | Embedding model identification used for stores created against this provider.                 |
| embedding_dimension | integer | Dimensionality of embedding vectors for this provider.                                        |
| type                | string  | Product type for this dynamic vector-store provider.                                          |
| config              |         | FAISS storage settings for this provider.                                                     |


## FaissVectorStoreProviderConfig


Storage config for a FAISS dynamic vector-store provider.


| Field | Type   | Description                                  |
|-------|--------|----------------------------------------------|
| path  | string | On-disk FAISS/SQLite path for this provider. |


## GraniteGuardianConfig


Configuration for the Granite Guardian moderation guardrail.


| Field                                  | Type    | Description                                                                                                                                                                                                                                                                 |
|----------------------------------------|---------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| url                                    | string  | Base URL of the OpenAI-compatible inference endpoint.                                                                                                                                                                                                                       |
| model_id                               | string  | Model name sent to the inference server. Override when the server registers the model under a different name (e.g. an Ollama tag). The prompt template is built for the 4.1 format.                                                                                         |
| api_key                                | string  | API key for the inference                                                                                                                                                                                                                                                   |
| max_retries                            | integer | Maximun number of retries                                                                                                                                                                                                                                                   |
| timeout                                | integer | Request timeout in seconds                                                                                                                                                                                                                                                  |
| verify_ssl                             |         | SSL certificate verification. Can be:<br />- True: Verify using system CA bundle (default, recommended)<br />- False: Disable verification (insecure, for dev only)<br />- str: Path to custom CA bundle file (for internal PKI)                                            |
| parallel                               |         | True to run all risk checks in parallel, False to run sequentially, or an integer 1-10 for explicit batch size.                                                                                                                                                             |
| risks                                  | array   | Risks to be considered while applying this guardrail                                                                                                                                                                                                                        |
| streaming_output_check_interval_tokens | integer | For risks with `output` in `points`, re-check the response against those risks approximately every N generated output tokens while streaming, plus once more over any remaining text once generation completes. Ignored when no configured risk targets the `output` point. |


## GraniteGuardianShieldConfiguration


Configuration for a named Granite Guardian guardrail shield.

Attributes:
    name: Unique, user-facing name identifying this shield instance.
    provider_id: Discriminator identifying this as a granite-guardian shield.
    config: Granite-guardian-specific configuration.


| Field       | Type   | Description                                                  |
|-------------|--------|--------------------------------------------------------------|
| name        | string | Unique, user-facing name identifying this shield instance.   |
| provider_id | string | Discriminator identifying this as a granite-guardian shield. |
| config      |        | Granite-guardian-specific configuration for this shield      |


## InMemoryCacheConfig


In-memory cache configuration.


| Field       | Type    | Description                                             |
|-------------|---------|---------------------------------------------------------|
| max_entries | integer | Maximum number of entries stored in the in-memory cache |


## InferenceConfiguration


Inference configuration.


| Field            | Type    | Description                                                                                                                                                                                                                                                                                                 |
|------------------|---------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| default_model    | string  | Identification of default model used when no other model is specified.                                                                                                                                                                                                                                      |
| default_provider | string  | Identification of default provider used when no other model is specified.                                                                                                                                                                                                                                   |
| context_windows  | object  | Deprecated: set metadata.context_window on the model's inference.providers[].allowed_models entry instead. Map of fully-qualified model identifier (e.g., "openai/gpt-5.6-luna") to context window size in tokens, used by conversation compaction when the model's catalog metadata has no context_window. |
| providers        | array   | Discriminated list of inference providers. Empty by default. The sibling default_model / default_provider keep their query-time routing meaning and are independent of this list.                                                                                                                           |
| max_infer_iters  | integer | Server-side default for the maximum number of inference iterations a model can perform in a single request. Prevents small models from looping indefinitely on tool calls. Per-request values take precedence over this default. Set to None to disable the limit.                                          |
| max_tool_calls   | integer | Server-side default for the maximum number of tool calls allowed in a single response. Prevents small models from exhausting the context window with repeated tool calls. Per-request values take precedence over this default. Set to None to disable the limit.                                           |


## JsonPathOperator


Supported operators for JSONPath evaluation.

Note: this is not a real model, just an enumeration of all supported JSONPath operators.




## JwkConfiguration


JWK (JSON Web Key) configuration.

A JSON Web Key (JWK) is a JavaScript Object Notation (JSON) data structure
that represents a cryptographic key.

Useful resources:

  - [JSON Web Key](https://openid.net/specs/draft-jones-json-web-key-03.html)
  - [RFC 7517](https://www.rfc-editor.org/rfc/rfc7517)


| Field             | Type   | Description                                                    |
|-------------------|--------|----------------------------------------------------------------|
| url               | string | HTTPS URL of the JWK (JSON Web Key) set used to validate JWTs. |
| jwt_configuration |        | JWT (JSON Web Token) configuration                             |


## JwtConfiguration


JWT (JSON Web Token) configuration.

JSON Web Token (JWT) is a compact, URL-safe means of representing
claims to be transferred between two parties.  The claims in a JWT
are encoded as a JSON object that is used as the payload of a JSON
Web Signature (JWS) structure or as the plaintext of a JSON Web
Encryption (JWE) structure, enabling the claims to be digitally
signed or integrity protected with a Message Authentication Code
(MAC) and/or encrypted.

Useful resources:

  - [JSON Web Token](https://en.wikipedia.org/wiki/JSON_Web_Token)
  - [RFC 7519](https://datatracker.ietf.org/doc/html/rfc7519)
  - [JSON Web Tokens](https://auth0.com/docs/secure/tokens/json-web-tokens)


| Field          | Type   | Description                                                    |
|----------------|--------|----------------------------------------------------------------|
| user_id_claim  | string | JWT claim name that uniquely identifies the user (subject ID). |
| username_claim | string | JWT claim name that provides the human-readable username.      |
| role_rules     | array  | Rules for extracting roles from JWT claims                     |


## JwtRoleRule


Rule for extracting roles from JWT claims.


| Field    | Type    | Description                                             |
|----------|---------|---------------------------------------------------------|
| jsonpath | string  | JSONPath expression to evaluate against the JWT payload |
| operator |         | JSON path comparison operator                           |
| negate   | boolean | If set to true, the meaning of the rule is negated      |
| value    |         | Value to compare against                                |
| roles    | array   | Roles to be assigned if the rule matches                |


## ModelContextProtocolServer


Model context protocol server configuration.

MCP (Model Context Protocol) servers provide tools and capabilities to the
AI agents. These are configured by this structure. Only MCP servers
defined in the lightspeed-stack.yaml configuration are available to the
agents. Tools configured in the OGX run.yaml are not accessible to
lightspeed-core agents.

Useful resources:

- [Model Context Protocol](https://modelcontextprotocol.io/docs/getting-started/intro)
- [MCP FAQs](https://modelcontextprotocol.io/faqs)
- [Wikipedia article](https://en.wikipedia.org/wiki/Model_Context_Protocol)


| Field                 | Type    | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
|-----------------------|---------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| name                  | string  | MCP server name that must be unique                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| provider_id           | string  | MCP provider identification                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| url                   | string  | URL of the MCP server                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| authorization_headers | object  | Headers to send to the MCP server. The map contains the header name and the path to a file containing the header value (secret). There are 3 special cases: 1. Usage of the kubernetes token in the header. To specify this use a string 'kubernetes' instead of the file path. 2. Usage of the client-provided token in the header. To specify this use a string 'client' instead of the file path. 3. Usage of the oauth token in the header. To specify this use a string 'oauth' instead of the file path. |
| headers               | array   | List of HTTP header names to automatically forward from the incoming request to this MCP server. Headers listed here are extracted from the original client request and included when calling the MCP server. This is useful when infrastructure components (e.g. API gateways) inject headers that MCP servers need, such as x-rh-identity in HCC. Header matching is case-insensitive. These headers are additive with authorization_headers and MCP-HEADERS.                                                |
| require_approval      |         | When to require human approval for tool invocations. 'always' requires approval for all tools, 'never' auto-approves, or use ApprovalFilter for granular control.                                                                                                                                                                                                                                                                                                                                              |
| timeout               | integer | Timeout in seconds for requests to the MCP server. If not specified, the default timeout from OGX will be used. Note: This field is reserved for future use when OGX adds timeout support.                                                                                                                                                                                                                                                                                                                     |


## ObservabilityConfiguration


OpenTelemetry observability configuration.

This configuration is automatically populated from OTEL_* environment variables
to provide visibility into the active tracing setup.

Attributes:
    otel: Dictionary of OTEL_* environment variables with secrets redacted.


| Field | Type   | Description                                                          |
|-------|--------|----------------------------------------------------------------------|
| otel  | object | Active OpenTelemetry configuration from OTEL_* environment variables |


## OgxConfiguration


OGX configuration.

OGX is a comprehensive system that provides a uniform set of tools
for building, scaling, and deploying generative AI applications, enabling
developers to create, integrate, and orchestrate multiple AI services and
capabilities into an adaptable setup.

Useful resources:

  - [OGX](https://ogx-ai.github.io/)
  - [Python OGX client](https://github.com/ogx-ai/ogx-client-python)
  - [Build AI Applications with OGX](https://ogx-ai.github.io/docs/building_applications)


| Field                 | Type    | Description                                                                                                                                                                                                                                                                                                                     |
|-----------------------|---------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| url                   | string  | URL to OGX service; used when library mode is disabled. Must be a valid HTTP or HTTPS URL.                                                                                                                                                                                                                                      |
| api_key               | string  | API key to access OGX service                                                                                                                                                                                                                                                                                                   |
| use_as_library_client | boolean | When set to true OGX will be used in library mode, not in server mode (default)                                                                                                                                                                                                                                                 |
| timeout               | integer | Timeout in seconds for requests to OGX service. Default is 180 seconds (3 minutes) to accommodate long-running RAG queries.                                                                                                                                                                                                     |
| max_retries           | integer | Maximum number of connection attempts before giving up. Used on startup to connect to OGX and retrieve its version. Connection attempts are retried with a fixed delay to handle the case where OGX is still starting up (e.g., when running as a sidecar in the same pod).                                                     |
| retry_delay           | integer | Delay in seconds between retry attempts. Used on startup to connect to OGX and retrieve its version. Connection attempts are retried with a fixed delay to handle the case where OGX is still starting up (e.g., when running as a sidecar in the same pod).                                                                    |
| config                |         | Backend-specific knobs for unified mode, where LCORE synthesizes the OGX run.yaml instead of reading an external file. Holds the baseline selector, an optional profile path, and a raw native_override escape hatch. Backend-agnostic high-level sections (e.g. inference.providers) live at the configuration root, not here. |


## OkpConfiguration


OKP (Offline Knowledge Portal) provider configuration.

Controls provider-specific behaviour for the OKP vector store.
Only relevant when ``"okp"`` is listed in ``rag.retrieval.inline.sources``
or ``rag.retrieval.tool.sources``.


| Field              | Type    | Description                                                                                                                                                                                                                                                |
|--------------------|---------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| rhokp_url          | string  | Base URL for the OKP server (http or https). Set to `${env.RH_SERVER_OKP}` in YAML to use the environment variable. When unset, the default from constants is used.                                                                                        |
| offline            | boolean | When True, use parent_id for OKP chunk source URLs. When False, use reference_url for chunk source URLs.                                                                                                                                                   |
| chunk_filter_query | string  | Additional OKP filter query applied to every OKP search request. Use Solr boolean syntax, e.g. 'product:ansible AND product:*openshift*'.                                                                                                                  |
| search_mode        | string  | Default Solr search mode for OKP queries. 'keyword' uses BM25 text search (no embedding model needed). 'hybrid' combines vector + keyword search. 'semantic' uses pure vector search. When unset, falls back to the global default ('hybrid').             |
| products           | array   | Product restrictions applied to every OKP search. Each entry names one product. Versions are OR-combined, and an empty versions list matches every version of that product. Several entries are OR-combined. When empty, OKP is not restricted by product. |
| max_chunks         | integer | Maximum number of chunks fetched from OKP.                                                                                                                                                                                                                 |


## OkpProductFilterConfiguration


One product restriction applied to every OKP search.

The server matches ``product`` exactly and OR-combines ``versions``.
An empty ``versions`` list matches that product at any version.
Several filters on one source are OR-combined.


| Field    | Type   | Description                                                                                            |
|----------|--------|--------------------------------------------------------------------------------------------------------|
| product  | string | Product slug, for example 'openshift_container_platform'.                                              |
| versions | array  | Versions to include, for example ['4.19', '4.20']. An empty list matches every version of the product. |


## OpenAIInferenceProviderConfig


Connection settings for an OpenAI inference provider.


| Field    | Type   | Description                                      |
|----------|--------|--------------------------------------------------|
| api_key  | string | API key used to authenticate requests to OpenAI. |
| base_url | string | Base URL for OpenAI API requests.                |


## OpenAIInferenceProviderEntry


OpenAI inference provider.


| Field                | Type    | Description                                                   |
|----------------------|---------|---------------------------------------------------------------|
| id                   | string  | Identifier for this inference provider instance.              |
| skip_model_discovery | boolean | Disable automatic model discovery for this provider.          |
| allowed_models       | array   | Models explicitly made available through this provider.       |
| model_profiles_path  | string  | Path to the file containing model profiles for this provider. |
| api_key_env          | string  | Deprecated: prefer config.api_key with ${env.VAR}.            |
| extra                | object  | Deprecated escape hatch for unmodeled provider knobs.         |
| type                 | string  | OpenAI remote inference provider.                             |
| config               |         | API key and optional base URL.                                |


## PgvectorVectorStoreProvider


Dynamic pgvector vector-store provider (runtime create capacity).


| Field               | Type    | Description                                                                                   |
|---------------------|---------|-----------------------------------------------------------------------------------------------|
| id                  | string  | OGX vector_io provider_id. Surrounding whitespace is stripped before validation and emission. |
| embedding_model     | string  | Embedding model identification used for stores created against this provider.                 |
| embedding_dimension | integer | Dimensionality of embedding vectors for this provider.                                        |
| type                | string  | Product type for this dynamic vector-store provider.                                          |
| config              |         | pgvector connection settings for this provider.                                               |


## PgvectorVectorStoreProviderConfig


Storage config for a pgvector dynamic vector-store provider.


| Field    | Type   | Description                                                                                        |
|----------|--------|----------------------------------------------------------------------------------------------------|
| host     | string | PostgreSQL host. Defaults to ${env.POSTGRES_HOST}.                                                 |
| port     |        | PostgreSQL port. Defaults to ${env.POSTGRES_PORT}. Accepts string placeholders and integer values. |
| db       | string | PostgreSQL database name. Defaults to ${env.POSTGRES_DATABASE}.                                    |
| user     | string | PostgreSQL user. Defaults to ${env.POSTGRES_USER}.                                                 |
| password | string | PostgreSQL password. Defaults to ${env.POSTGRES_PASSWORD}.                                         |


## PostgreSQLDatabaseConfiguration


PostgreSQL database configuration.

PostgreSQL database is used by Lightspeed Core Stack service for storing
information about conversation IDs. It can also be leveraged to store
conversation history and information about quota usage.

Useful resources:

- [Psycopg: connection classes](https://www.psycopg.org/psycopg3/docs/api/connections.html)
- [PostgreSQL connection strings](https://www.connectionstrings.com/postgresql/)
- [How to Use PostgreSQL in Python](https://www.freecodecamp.org/news/postgresql-in-python/)


| Field        | Type    | Description                                                                                                             |
|--------------|---------|-------------------------------------------------------------------------------------------------------------------------|
| host         | string  | Database server host or socket directory                                                                                |
| port         | integer | Database server port                                                                                                    |
| db           | string  | Database name to connect to                                                                                             |
| user         | string  | Database user name used to authenticate                                                                                 |
| password     | string  | Password used to authenticate                                                                                           |
| namespace    | string  | Database namespace                                                                                                      |
| ssl_mode     | string  | SSL mode                                                                                                                |
| gss_encmode  | string  | This option determines whether or with what priority a secure GSS TCP/IP connection will be negotiated with the server. |
| ca_cert_path | string  | Path to CA certificate                                                                                                  |


## QuestionValidityConfig


Configuration for the question validity guardrail.


| Field                     | Type   | Description                                                                |
|---------------------------|--------|----------------------------------------------------------------------------|
| model_id                  | string | The model_id to use for the guard                                          |
| model_prompt              | string | The default prompt sent to the LLM used to validate the Users' question.   |
| invalid_question_response | string | The default response when the Users' question is determined to be invalid. |


## QuestionValidityShieldConfiguration


Configuration for a named question-validity guardrail shield.

Attributes:
    name: Unique, user-facing name identifying this shield instance.
    provider_id: Discriminator identifying this as a question-validity shield.
    config: Question-validity-specific configuration.


| Field       | Type   | Description                                                   |
|-------------|--------|---------------------------------------------------------------|
| name        | string | Unique, user-facing name identifying this shield instance.    |
| provider_id | string | Discriminator identifying this as a question-validity shield. |
| config      |        | Question-validity-specific configuration for this shield.     |


## QuotaHandlersConfiguration


Quota limiter configuration.

It is possible to limit quota usage per user or per service or services
(that typically run in one cluster). Each limit is configured as a separate
_quota limiter_. It can be of type `user_limiter` or `cluster_limiter`
(which is name that makes sense in OpenShift deployment).


| Field                | Type    | Description                                           |
|----------------------|---------|-------------------------------------------------------|
| sqlite               |         | SQLite database configuration                         |
| postgres             |         | PostgreSQL database configuration                     |
| limiters             | array   | Quota limiters configuration                          |
| scheduler            |         | Quota scheduler configuration                         |
| enable_token_history | boolean | Enables storing information about token usage history |


## QuotaLimiterConfiguration


Configuration for one quota limiter.

There are three configuration options for each limiter:

1. ``period`` is specified in a human-readable form, see
   https://www.postgresql.org/docs/current/datatype-datetime.html#DATATYPE-INTERVAL-INPUT
   for all possible options. When the end of the period is reached, the
   quota is reset or increased. With the SQLite storage the period must be
   a modifier of the SQLite function ``datetime()`` that moves the time
   forward, for example ``7 days``; ``1 week`` is rejected.
2. ``initial_quota`` is the value set at the beginning of the period.
3. ``quota_increase`` is the value (if specified) used to increase the
   quota when the period is reached.

There are two basic use cases:

1. When the quota needs to be reset to a specific value periodically (for
   example on a weekly or monthly basis), set ``initial_quota`` to the
   required value.
2. When the quota needs to be increased by a specific value periodically
   (for example on a daily basis), set ``quota_increase``.


| Field          | Type    | Description                                                |
|----------------|---------|------------------------------------------------------------|
| type           | string  | Quota limiter type, either user_limiter or cluster_limiter |
| name           | string  | Human readable quota limiter name                          |
| initial_quota  | integer | Quota set at beginning of the period                       |
| quota_increase | integer | Delta value used to increase quota when period is reached  |
| period         | string  | Period specified in human readable form                    |


## QuotaSchedulerConfiguration


Quota scheduler configuration.


| Field                       | Type    | Description                                                                                                                                                         |
|-----------------------------|---------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| period                      | integer | Quota scheduler period specified in seconds                                                                                                                         |
| database_reconnection_count | integer | Database reconnection count on startup. When database for quota is not available on startup, the service tries to reconnect N times with specified delay.           |
| database_reconnection_delay | integer | Database reconnection delay specified in seconds. When database for quota is not available on startup, the service tries to reconnect N times with specified delay. |


## RHIdentityConfiguration


Red Hat Identity authentication configuration.


| Field                 | Type    | Description                                                                                                                          |
|-----------------------|---------|--------------------------------------------------------------------------------------------------------------------------------------|
| required_entitlements | array   | List of all required entitlements.                                                                                                   |
| max_header_size       | integer | Maximum allowed size in bytes for the base64-encoded x-rh-identity header. Headers exceeding this size are rejected before decoding. |


## RagConfiguration


Unified RAG configuration.

Groups all RAG-related settings: BYOK stores, OKP provider, and
retrieval strategies (inline and tool).


| Field     | Type | Description                                                                                                  |
|-----------|------|--------------------------------------------------------------------------------------------------------------|
| byok      |      | Bring Your Own Knowledge store configurations and settings.                                                  |
| okp       |      | OKP provider settings. Only used when 'okp' is listed in retrieval.inline.sources or retrieval.tool.sources. |
| retrieval |      | Inline and tool retrieval strategy settings.                                                                 |


## RagStore


BYOK (Bring Your Own Knowledge) RAG store configuration.


| Field                  | Type    | Description                                                                                                                                                                                    |
|------------------------|---------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| rag_id                 | string  | Unique RAG ID                                                                                                                                                                                  |
| backend                | string  | Type of RAG database (e.g. 'faiss', 'pgvector').                                                                                                                                               |
| embedding_model        | string  | Embedding model identification                                                                                                                                                                 |
| embedding_dimension    | integer | Dimensionality of embedding vectors.                                                                                                                                                           |
| vector_db_id           | string  | Vector database identification.                                                                                                                                                                |
| db_path                | string  | Path to RAG database. Required for faiss backend.                                                                                                                                              |
| score_multiplier       | number  | Multiplier applied to relevance scores from this vector store. Used to weight results when querying multiple knowledge sources. Values > 1 boost this store's results; values < 1 reduce them. |
| relevance_cutoff_score | number  | Minimum raw similarity score to consider a result relevant. Results with a similarity score below this threshold are not returned.                                                             |
| host                   | string  | PostgreSQL host for pgvector backend. Defaults to ${env.POSTGRES_HOST} when backend is pgvector.                                                                                               |
| port                   |         | PostgreSQL port for pgvector backend. Defaults to ${env.POSTGRES_PORT} when backend is pgvector.                                                                                               |
| db                     | string  | PostgreSQL database name for pgvector backend. Defaults to ${env.POSTGRES_DATABASE} when backend is pgvector.                                                                                  |
| user                   | string  | PostgreSQL user for pgvector backend. Defaults to ${env.POSTGRES_USER} when backend is pgvector.                                                                                               |
| password               | string  | PostgreSQL password for pgvector backend. Defaults to ${env.POSTGRES_PASSWORD} when backend is pgvector.                                                                                       |


## RedactionConfig


Configuration for PII redaction with regex-based rules.

Rules are validated and compiled at construction time. Invalid
regex patterns raise a ``ValueError`` immediately.

Attributes:
    rules: Ordered list of redaction rules applied sequentially.
    case_sensitive: When False, patterns are compiled with
        ``re.IGNORECASE``. Defaults to False.


| Field          | Type    | Description                                          |
|----------------|---------|------------------------------------------------------|
| rules          | array   | Ordered list of PII redaction rules                  |
| case_sensitive | boolean | When False, patterns are compiled with re.IGNORECASE |


## RedactionRule


A single regex-based redaction rule.

Attributes:
    pattern: Raw regex pattern string to match sensitive data.
    replacement: Text to substitute for each match.
    case_sensitive: Per-rule override for case sensitivity.
        When None, the global ``RedactionConfig.case_sensitive``
        flag applies.


| Field          | Type    | Description                                                                    |
|----------------|---------|--------------------------------------------------------------------------------|
| pattern        | string  | Regex pattern to match sensitive data                                          |
| replacement    | string  | Replacement string for matched text                                            |
| case_sensitive | boolean | Per-rule case sensitivity override. When None, the global config flag applies. |


## RedactionShieldConfiguration


Configuration for a named PII-redaction guardrail shield.

Attributes:
    name: Unique, user-facing name identifying this shield instance.
    provider_id: Discriminator identifying this as a redaction shield.
    config: Redaction-specific configuration.


| Field       | Type   | Description                                                |
|-------------|--------|------------------------------------------------------------|
| name        | string | Unique, user-facing name identifying this shield instance. |
| provider_id | string | Discriminator identifying this as a redaction shield.      |
| config      |        | Redaction-specific configuration for this shield.          |


## RerankerConfiguration


Reranker configuration for RAG chunk reranking.


| Field    | Type    | Description                                                                                                                                                                                                                                                  |
|----------|---------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| enabled  | boolean | When True, reranking applied to RAG chunks. When False, reranking is disabled and original scoring used.                                                                                                                                                     |
| provider | string  | The `id` of the inference provider in `inference.providers` that loads this cross-encoder (typically `sentence_transformers`).                                                                                                                               |
| model    | string  | Hugging Face cross-encoder model id used for reranking. When it matches `provider`, the sentence-transformers provider also registers it in its catalog at startup (`name` and backend id both set to this value) if not already listed in `allowed_models`. |


## RetrievalConfiguration


Configuration for inline and tool retrieval strategies.


| Field  | Type | Description                                          |
|--------|------|------------------------------------------------------|
| inline |      | Inline RAG: context injected before the LLM request. |
| tool   |      | Tool RAG: LLM can call file_search on demand.        |


## RetrievalStrategyConfiguration


Configuration for a single retrieval strategy (inline or tool).


| Field      | Type    | Description                                                                              |
|------------|---------|------------------------------------------------------------------------------------------|
| sources    | array   | RAG IDs to use for this retrieval strategy. Use 'okp' to include the OKP vector store.   |
| max_chunks | integer | Maximum number of chunks returned by this retrieval strategy.                            |
| reranker   |         | Neural reranking of RAG chunks using cross-encoder. Only applicable to inline retrieval. |


## RiskDefinition


Definition for a custom risk category.

Custom risks allow applications to add use-case-specific safety checks
beyond the standard harm, jailbreak, leetspeak, amnesia, and
history_politics checks.
Example:
    liability_risk = RiskDefinition(
        name="liability",
        description="Content requesting legal, medical, or financial advice",
        threshold=0.55,
        points=["input"],
    )
    pii_risk = RiskDefinition(
        name="pii_request",
        description="User is asking the AI to reveal personal information",
        threshold=0.50,
        points=["input", "tool"],
    )
Note:
    To enable think mode (detailed reasoning) for a risk, add the risk name
    to the `thinking_enabled` list in `ModerationConfig`. Do not set
    `enable_thinking` directly - it is managed internally.


| Field             | Type    | Description                                                                                                                                            |
|-------------------|---------|--------------------------------------------------------------------------------------------------------------------------------------------------------|
| name              | string  | Unique identifier for this risk (e.g., 'liability', 'competitor_mention')                                                                              |
| description       | string  | Risk definition text passed to Granite Guardian as custom_criteria                                                                                     |
| threshold         | number  | Score threshold for flagging (lower = more sensitive)                                                                                                  |
| enabled           | boolean | Whether to run this check                                                                                                                              |
| enable_thinking   | boolean | Internal field - set via ModerationConfig.thinking_enabled list, not directly. When True, Granite Guardian provides detailed reasoning before scoring. |
| points            | array   | Where this risk is evaluated: `input` (user message), `output` (model response), or `tool` (tool/MCP content).                                         |
| violation_message | string  | Message to be displayed when this risk is violated                                                                                                     |


## RlsapiV1Configuration


Configuration for the rlsapi v1 /infer endpoint.

Settings specific to the RHEL Lightspeed Command Line Assistant (CLA)
stateless inference endpoint. Kept separate from shared configuration
sections so that CLA-specific options do not affect other endpoints.


| Field               | Type    | Description                                                                                                                                                                                                                                                                                |
|---------------------|---------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| allow_verbose_infer | boolean | Allow /v1/infer to return extended metadata (tool_calls, rag_chunks, token_usage) when the client sends "include_metadata": true. Should NOT be enabled in production. If production use is needed, consider RBAC-based access control via an Action.RLSAPI_V1_INFER authorization rule.   |
| quota_subject       | string  | Identity field used as the quota subject for /v1/infer. When set, token quota enforcement is enabled for this endpoint. Requires quota_handlers to be configured. "org_id" and "system_id" require rh-identity authentication; falls back to user_id when rh-identity data is unavailable. |


## SQLiteDatabaseConfiguration


SQLite database configuration.


| Field   | Type   | Description                                                                                                                                                                                       |
|---------|--------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| db_path | string | Path to file where SQLite database is stored. The parent directory is created when it does not exist; a path whose directory cannot be created is reported at startup with the path in the error. |


## SavedPromptsConfiguration


Configuration for saved prompts feature limits.

Controls the maximum number of prompts a user can save, the maximum
display name (title) length, and the maximum prompt content length.
Omitted fields use the defaults defined in constants.

Attributes:
    max_prompts_per_user: Maximum number of saved prompts allowed per user.
    max_display_name_length: Maximum character length for the prompt display name.
    max_content_length: Maximum character length for the prompt content body.


| Field                   | Type    | Description                                                                                   |
|-------------------------|---------|-----------------------------------------------------------------------------------------------|
| max_prompts_per_user    | integer | Maximum number of saved prompts a user can create. Defaults to 50. Cannot exceed 200.         |
| max_display_name_length | integer | Maximum character length for prompt display name (title). Defaults to 255. Cannot exceed 255. |
| max_content_length      | integer | Maximum character length for the prompt content body. Defaults to 10000. Cannot exceed 30000. |


## SentenceTransformersInferenceProviderConfig


Settings for the local sentence-transformers inference provider.


| Field     | Type   | Description                                          |
|-----------|--------|------------------------------------------------------|
| device    | string | Device on which to run sentence-transformers models. |
| cache_dir | string | Directory where Hugging Face model files are cached. |


## SentenceTransformersInferenceProviderEntry


Local sentence-transformers inference provider.


| Field                | Type    | Description                                                   |
|----------------------|---------|---------------------------------------------------------------|
| id                   | string  | Identifier for this inference provider instance.              |
| skip_model_discovery | boolean | Disable automatic model discovery for this provider.          |
| allowed_models       | array   | Models explicitly made available through this provider.       |
| model_profiles_path  | string  | Path to the file containing model profiles for this provider. |
| api_key_env          | string  | Deprecated: prefer config.api_key with ${env.VAR}.            |
| extra                | object  | Deprecated escape hatch for unmodeled provider knobs.         |
| type                 | string  | Local sentence-transformers embedding and rerank provider.    |
| config               |         | Optional device and Hugging Face cache directory.             |


## ServiceConfiguration


Service configuration.

Lightspeed Core Stack is a REST API service that accepts requests on a
specified hostname and port. It is also possible to enable authentication
and specify the number of Uvicorn workers. When more workers are specified,
the service can handle requests concurrently.


| Field                                 | Type    | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
|---------------------------------------|---------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| host                                  | string  | Service hostname                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| port                                  | integer | Service port                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| base_url                              | string  | Externally reachable base URL for the service; needed for A2A support.                                                                                                                                                                                                                                                                                                                                                                                                         |
| auth_enabled                          | boolean | Enables the authentication subsystem                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| workers                               | integer | Number of Uvicorn worker processes to start                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| max_concurrent_file_uploads           | integer | Maximum number of file uploads (POST /v1/files) processed concurrently per worker. Each in-flight upload can hold up to the configured maximum file size in memory, so this bounds worst-case memory usage from concurrent uploads. Additional uploads are rejected with 429 until a slot frees up.                                                                                                                                                                            |
| max_concurrent_vector_store_attaches  | integer | Maximum number of vector store file attachments (POST /v1/vector-stores/{id}/files) processed concurrently per worker. Each in-flight attachment re-reads and chunks the source file, so this bounds worst-case memory usage independently of max_concurrent_file_uploads. Additional attachments are rejected with 429 until a slot frees up.                                                                                                                                 |
| delete_file_after_vector_store_attach | boolean | When true, deletes a file (POST /v1/files) once it has been successfully attached to a vector store, since the vector store keeps its own chunked/embedded copy of the content. Defaults to false to match the OpenAI Files API, where a file remains reusable across multiple vector stores until the caller explicitly deletes it - enabling this makes attached files single-use: re-attaching the same file_id to another vector store will fail once it has been deleted. |
| color_log                             | boolean | Enables colorized logging                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| access_log                            | boolean | Enables logging of all access information                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| tls_config                            |         | Transport Layer Security configuration for HTTPS support                                                                                                                                                                                                                                                                                                                                                                                                                       |
| root_path                             | string  | ASGI root path for serving behind a reverse proxy on a subpath                                                                                                                                                                                                                                                                                                                                                                                                                 |
| cors                                  |         | Cross-Origin Resource Sharing configuration for cross-domain requests                                                                                                                                                                                                                                                                                                                                                                                                          |


## SkillsConfiguration


Agent skills configuration.

Specifies paths to skill directories. Skill metadata (name, description)
is read from SKILL.md frontmatter at startup.

Each path can point to either:
- A directory containing a SKILL.md file (single skill)
- A directory containing subdirectories with SKILL.md files (multiple skills)

Paths are validated at startup to ensure they exist and contain valid SKILL.md files.


| Field | Type  | Description                                                                |
|-------|-------|----------------------------------------------------------------------------|
| paths | array | Paths to skill directories or directories containing skill subdirectories. |


## SplunkConfiguration


Splunk HEC (HTTP Event Collector) configuration.

Splunk HEC allows sending events directly to Splunk over HTTP/HTTPS.
This configuration is used to send telemetry events for inference
requests to the corporate Splunk deployment.

Useful resources:

  - [Splunk HEC Docs](https://docs.splunk.com/Documentation/SplunkCloud)
  - [About HEC](https://docs.splunk.com/Documentation/Splunk/latest/Data)


| Field      | Type    | Description                                                  |
|------------|---------|--------------------------------------------------------------|
| enabled    | boolean | Enable or disable Splunk HEC integration.                    |
| url        | string  | Splunk HEC endpoint URL.                                     |
| token_path | string  | Path to file containing the Splunk HEC authentication token. |
| index      | string  | Target Splunk index for events.                              |
| source     | string  | Event source identifier.                                     |
| timeout    | integer | HTTP timeout in seconds for HEC requests.                    |
| verify_ssl | boolean | Whether to verify SSL certificates for HEC endpoint.         |


## TLSConfiguration


TLS configuration.

Transport Layer Security (TLS) is a cryptographic protocol designed to
provide communications security over a computer network, such as the
Internet. The protocol is widely used in applications such as email,
instant messaging, and voice over IP, but its use in securing HTTPS remains
the most publicly visible.

Useful resources:

  - [FastAPI HTTPS Deployment](https://fastapi.tiangolo.com/deployment/https/)
  - [Transport Layer Security Overview](https://en.wikipedia.org/wiki/Transport_Layer_Security)
  - [What is TLS](https://www.ssltrust.eu/learning/ssl/transport-layer-security-tls)


| Field                | Type   | Description                                                              |
|----------------------|--------|--------------------------------------------------------------------------|
| tls_certificate_path | string | SSL/TLS certificate file path for HTTPS support.                         |
| tls_key_path         | string | SSL/TLS private key file path for HTTPS support.                         |
| tls_key_password     | string | Path to file containing the password to decrypt the SSL/TLS private key. |


## TrustedProxyConfiguration


Configuration for trusted-proxy auth module.


| Field                    | Type   | Description                                                                                                                                                                                                                                                                                                      |
|--------------------------|--------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| user_header              | string | HTTP header containing the forwarded user identity.                                                                                                                                                                                                                                                              |
| allowed_service_accounts | array  | Optional allowlist of Kubernetes ServiceAccount identities permitted to act as trusted proxies. When set to null/omitted, any ServiceAccount with a valid token is accepted. When set to a non-empty list, only the listed ServiceAccounts are allowed. An empty list behaves the same as null (no restriction). |


## TrustedProxyServiceAccount


A Kubernetes ServiceAccount identity for trusted-proxy allowlist.


| Field     | Type   | Description                                 |
|-----------|--------|---------------------------------------------|
| namespace | string | Kubernetes namespace of the ServiceAccount. |
| name      | string | Name of the Kubernetes ServiceAccount.      |


## UnifiedOgxConfig


Backend-specific knobs for unified-mode OGX synthesis.

Per Decision S5 of the design spike, backend-agnostic high-level sections
(inference, ...) live at the configuration root, not here. This block holds
only the OGX-specific synthesis controls: which baseline to start
from, an optional profile file, and a raw native_override escape hatch.

Attributes:
    baseline: Synthesis starting point. "default" begins from LCORE's
        built-in baseline (src/data/default_run.yaml), which ships no
        LLM provider since 0.8; declare yours under `inference.providers`.
        "byo-llm" is the same baseline, kept as an alias for 0.7
        configurations. "empty" begins from an empty dict (used by the
        migration tool for an exact round-trip). Ignored when `profile`
        is set.
    profile: Optional path to a user-authored run.yaml-shaped file used as
        the synthesis baseline. Relative paths resolve against the directory
        of the loaded lightspeed-stack.yaml.
    native_override: Raw OGX schema deep-merged last (maps merge
        recursively, lists and scalars replace). The escape hatch for
        anything the high-level sections do not express. Note:
        `registered_resources.models` is a list, so a native_override
        that sets it replaces — not merges with — any LLM models LCORE
        auto-registered from `inference.providers[].allowed_models`.


| Field           | Type   | Description                                                                                                                                                                                                                                                                          |
|-----------------|--------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| baseline        | string | Synthesis starting point: 'default' uses LCORE's built-in baseline, which ships no LLM provider since 0.8 (declare yours under inference.providers); 'byo-llm' is the same baseline, kept as an alias for 0.7 configurations; 'empty' starts from {}. Ignored when 'profile' is set. |
| profile         | string | Path to a run.yaml-shaped baseline file. Relative paths resolve against the directory of the loaded lightspeed-stack.yaml.                                                                                                                                                           |
| native_override | object | Raw OGX schema deep-merged last (maps merge recursively; lists and scalars replace). Note: setting registered_resources.models here replaces, not merges with, any LLM models LCORE auto-registered from inference.providers[].allowed_models.                                       |


## UserDataCollection


User data collection configuration.


| Field               | Type    | Description                                                                        |
|---------------------|---------|------------------------------------------------------------------------------------|
| feedback_enabled    | boolean | When set to true the user feedback is stored and later sent for analysis.          |
| feedback_storage    | string  | Path to directory where feedback will be saved for further processing.             |
| transcripts_enabled | boolean | When set to true the conversation history is stored and later sent for analysis.   |
| transcripts_storage | string  | Path to directory where conversation history will be saved for further processing. |


## VectorStoreConfiguration


Configuration for dynamic vector-store providers.

Mirrors ``InferenceConfiguration``: a providers list plus a sibling
``default_provider`` pointer, rather than a per-entry default flag.

Attributes:
    default_provider: Provider id used for vector_stores.default_* in the
        synthesized OGX config. Required when providers is
        non-empty; must match one of providers[].id. Must be omitted when
        providers is empty.
    providers: Dynamic vector-store provider capacity for runtime
        POST /v1/vector-stores creates. Not the same as rag.byok.stores (static
        registered corpora).


| Field            | Type   | Description                                                                                                                                         |
|------------------|--------|-----------------------------------------------------------------------------------------------------------------------------------------------------|
| default_provider | string | Provider id used for vector_stores.default_* in the synthesized OGX config. Required when providers is non-empty; must match one of providers[].id. |
| providers        | array  | Dynamic vector-store provider capacity for runtime POST /v1/vector-stores creates. Not the same as rag.byok.stores (static registered corpora).     |


## VertexAIInferenceProviderConfig


Connection settings for a Vertex AI inference provider.

Authentication uses Google Application Default Credentials. Set
GOOGLE_APPLICATION_CREDENTIALS in the environment when a credentials file
is required; there is no credentials path field in config.


| Field    | Type   | Description                                          |
|----------|--------|------------------------------------------------------|
| project  | string | Google Cloud project ID used for Vertex AI requests. |
| location | string | Google Cloud location used for Vertex AI requests.   |


## VertexAIInferenceProviderEntry


Vertex AI inference provider.


| Field                | Type    | Description                                                   |
|----------------------|---------|---------------------------------------------------------------|
| id                   | string  | Identifier for this inference provider instance.              |
| skip_model_discovery | boolean | Disable automatic model discovery for this provider.          |
| allowed_models       | array   | Models explicitly made available through this provider.       |
| model_profiles_path  | string  | Path to the file containing model profiles for this provider. |
| api_key_env          | string  | Deprecated: prefer config.api_key with ${env.VAR}.            |
| extra                | object  | Deprecated escape hatch for unmodeled provider knobs.         |
| type                 | string  | Google Vertex AI remote inference provider.                   |
| config               |         | GCP project and location.                                     |


## VllmInferenceProviderConfig


Connection settings for a vLLM inference provider.


| Field    | Type   | Description                                                                                                   |
|----------|--------|---------------------------------------------------------------------------------------------------------------|
| base_url | string | Base URL for the vLLM API.                                                                                    |
| api_key  | string | API key used to authenticate requests to vLLM.                                                                |
| oauth    |        | OAuth2 settings for fetching and refreshing access tokens for this provider. Mutually exclusive with api_key. |


## VllmInferenceProviderEntry


vLLM inference provider.


| Field                | Type    | Description                                                   |
|----------------------|---------|---------------------------------------------------------------|
| id                   | string  | Identifier for this inference provider instance.              |
| skip_model_discovery | boolean | Disable automatic model discovery for this provider.          |
| allowed_models       | array   | Models explicitly made available through this provider.       |
| model_profiles_path  | string  | Path to the file containing model profiles for this provider. |
| api_key_env          | string  | Deprecated: prefer config.api_key with ${env.VAR}.            |
| extra                | object  | Deprecated escape hatch for unmodeled provider knobs.         |
| type                 | string  | vLLM OpenAI-compatible remote inference provider.             |
| config               |         | Base URL, optional API key, and optional OAuth2 settings.     |


## VllmOAuthConfiguration


OAuth2 configuration for a vLLM inference provider.


| Field              | Type   | Description                                                                                                                                                                                                                                          |
|--------------------|--------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| token_url          | string | OAuth2 token endpoint that issues access tokens.                                                                                                                                                                                                     |
| client_id          | string | OAuth2 client ID used to authenticate at the token endpoint.                                                                                                                                                                                         |
| client_secret      | string | OAuth2 client secret used to authenticate at the token endpoint.                                                                                                                                                                                     |
| scope              | string | Permissions to request, as a space-separated list. Sent only when set. Examples: 'inference' (a Keycloak or Okta custom scope), 'api://<app-id>/.default' (Microsoft Entra ID v2), 'vllm/invoke' (an AWS Cognito resource-server scope).             |
| audience           | string | The API the token is for, sent as the 'audience' parameter only when set. Auth0 requires it for client credentials. Example: 'https://vllm.example.com'. Any string; not validated as a URL.                                                         |
| resource           | string | The API the token is for, sent as the RFC 8707 'resource' parameter only when set. Microsoft Entra ID v1 and ADFS use it instead of 'audience'. Examples: 'https://vllm.example.com', or an application ID GUID. Any string; not validated as a URL. |
| grant_type         | string | OAuth2 grant type for the token request. Supported: 'client_credentials'.                                                                                                                                                                            |
| client_auth_method | string | How the client authenticates at the token endpoint. Supported values: 'post_body' sends client_id and client_secret in the form body (client_secret_post); 'basic_auth' sends them as an HTTP Basic header (client_secret_basic).                    |


## WatsonxInferenceProviderConfig


Connection settings for a WatsonX inference provider.


| Field      | Type   | Description                                          |
|------------|--------|------------------------------------------------------|
| api_key    | string | API key used to authenticate requests to watsonx.ai. |
| project_id | string | IBM Cloud project ID used for watsonx.ai requests.   |
| base_url   | string | Base URL for the watsonx.ai API.                     |


## WatsonxInferenceProviderEntry


WatsonX inference provider.


| Field                | Type    | Description                                                   |
|----------------------|---------|---------------------------------------------------------------|
| id                   | string  | Identifier for this inference provider instance.              |
| skip_model_discovery | boolean | Disable automatic model discovery for this provider.          |
| allowed_models       | array   | Models explicitly made available through this provider.       |
| model_profiles_path  | string  | Path to the file containing model profiles for this provider. |
| api_key_env          | string  | Deprecated: prefer config.api_key with ${env.VAR}.            |
| extra                | object  | Deprecated escape hatch for unmodeled provider knobs.         |
| type                 | string  | IBM WatsonX remote inference provider.                        |
| config               |         | API key, project ID, and base URL.                            |
