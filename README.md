# Lightspeed Core Stack (LCS)

## About The Project

[![GitHub Pages](https://img.shields.io/badge/%20-GitHub%20Pages-informational)](https://lightspeed-core.github.io/lightspeed-stack/)
[![License](https://img.shields.io/badge/license-Apache-blue)](https://github.com/lightspeed-core/lightspeed-stack/blob/main/LICENSE)
[![made-with-python](https://img.shields.io/badge/Made%20with-Python-1f425f.svg)](https://www.python.org/)
[![Required Python version](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Flightspeed-core%2Flightspeed-stack%2Frefs%2Fheads%2Fmain%2Fpyproject.toml)](https://www.python.org/)
[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/lightspeed-core/lightspeed-stack)
[![Tag](https://img.shields.io/github/v/tag/lightspeed-core/lightspeed-stack)](https://github.com/lightspeed-core/lightspeed-stack/releases/tag/0.8.0rc2)

Lightspeed Core Stack (LCS) is an AI-powered assistant that provides answers to product questions using backend LLM services, agents, and RAG databases.

The service includes comprehensive user data collection capabilities for various types of user interaction data, which can be exported to Red Hat's Dataverse for analysis using the companion [lightspeed-to-dataverse-exporter](https://github.com/lightspeed-core/lightspeed-to-dataverse-exporter) service.


<!-- vim-markdown-toc GFM -->

* [Architecture](#architecture)
* [Prerequisites](#prerequisites)
* [Installation](#installation)
    * [Clone the Repository](#clone-the-repository)
    * [System-Specific Installation](#system-specific-installation)
* [Run LCS locally](#run-lcs-locally)
    * [Container Runtime Requirements](#container-runtime-requirements)
* [Configuration](#configuration)
    * [Agentic Capabilities](#agentic-capabilities)
    * [LLM Compatibility](#llm-compatibility)
    * [Set LLM provider and model](#set-llm-provider-and-model)
    * [Selecting provider and model](#selecting-provider-and-model)
        * [Provider and model selection in REST API request](#provider-and-model-selection-in-rest-api-request)
        * [Default provider and model](#default-provider-and-model)
    * [Supported providers](#supported-providers)
    * [Integration with OGX](#integration-with-ogx)
    * [OGX as separate server](#ogx-as-separate-server)
        * [MCP Server and Tool Configuration](#mcp-server-and-tool-configuration)
            * [Configuring MCP Servers](#configuring-mcp-servers)
            * [Configuring MCP Server Authentication](#configuring-mcp-server-authentication)
                * [1. Static Tokens from Files (Recommended for Service Credentials)](#1-static-tokens-from-files-recommended-for-service-credentials)
                * [2. Kubernetes Service Account Tokens (For K8s Deployments)](#2-kubernetes-service-account-tokens-for-k8s-deployments)
                * [3. Client-Provided Tokens (For Per-User Authentication)](#3-client-provided-tokens-for-per-user-authentication)
                * [4. OAuth (For MCP Servers Requiring OAuth)](#4-oauth-for-mcp-servers-requiring-oauth)
                * [5. Automatic Header Propagation (For Gateway-Injected Headers)](#5-automatic-header-propagation-for-gateway-injected-headers)
                * [Client-Authenticated MCP Servers Discovery](#client-authenticated-mcp-servers-discovery)
                * [Combining Authentication Methods](#combining-authentication-methods)
                * [Authentication Method Comparison](#authentication-method-comparison)
                * [Important: Automatic Server Skipping](#important-automatic-server-skipping)
        * [OGX project and configuration](#ogx-project-and-configuration)
        * [Check connection to OGX](#check-connection-to-ogx)
    * [OGX as client library](#ogx-as-client-library)
    * [OGX version check](#ogx-version-check)
    * [User data collection](#user-data-collection)
    * [System prompt](#system-prompt)
        * [System Prompt Path](#system-prompt-path)
        * [System Prompt Literal](#system-prompt-literal)
        * [Custom Profile](#custom-profile)
        * [Control model/provider overrides via authorization](#control-modelprovider-overrides-via-authorization)
    * [Agent Skills](#agent-skills)
    * [Safety Shields](#safety-shields)
    * [Authentication](#authentication)
    * [CORS](#cors)
        * [Default values](#default-values)
    * [Allow credentials](#allow-credentials)
* [RAG Configuration](#rag-configuration)
    * [Example configurations for inference](#example-configurations-for-inference)
* [Usage](#usage)
    * [CLI options](#cli-options)
        * [Dumping configuration](#dumping-configuration)
        * [Dumping configuration schema](#dumping-configuration-schema)
    * [Make targets](#make-targets)
    * [Running Linux container image](#running-linux-container-image)
    * [Building Container Images](#building-container-images)
        * [OGX as Separate Service (Server Mode)](#ogx-as-separate-service-server-mode)
            * [macOS (arm64)](#macos-arm64)
        * [OGX as Library (Library Mode)](#ogx-as-library-library-mode)
            * [macOS](#macos)
        * [Verify it's running properly](#verify-its-running-properly)
    * [Custom Container Image](#custom-container-image)
* [Endpoints](#endpoints)
    * [OpenAPI specification](#openapi-specification)
    * [Readiness Endpoint](#readiness-endpoint)
    * [Liveness Endpoint](#liveness-endpoint)
    * [Models endpoint](#models-endpoint)
    * [Skills endpoint](#skills-endpoint)
    * [Saved prompts endpoints](#saved-prompts-endpoints)
* [Database structure](#database-structure)
* [Publish the service as Python package on PyPI](#publish-the-service-as-python-package-on-pypi)
    * [Generate distribution archives to be uploaded into Python registry](#generate-distribution-archives-to-be-uploaded-into-python-registry)
    * [Upload distribution archives into selected Python registry](#upload-distribution-archives-into-selected-python-registry)
    * [Packages on PyPI and Test PyPI](#packages-on-pypi-and-test-pypi)
* [Security policy](#security-policy)
* [Contributing](#contributing)
* [Testing](#testing)
* [Releasing](#releasing)
* [License](#license)
* [Additional tools](#additional-tools)
    * [Utility to generate OpenAPI schema](#utility-to-generate-openapi-schema)
        * [Path](#path)
        * [Usage](#usage-1)
    * [Makefile target to generate OpenAPI specification](#makefile-target-to-generate-openapi-specification)
    * [Generate the configuration reference](#generate-the-configuration-reference)
    * [Utility to generate documentation from source code](#utility-to-generate-documentation-from-source-code)
        * [Path](#path-1)
        * [Usage](#usage-2)
* [Data Export Integration](#data-export-integration)
    * [Quick Integration](#quick-integration)
    * [Documentation](#documentation)
* [Project structure](#project-structure)
    * [Configuration classes](#configuration-classes)
    * [REST API](#rest-api)
    * [Sequence diagrams](#sequence-diagrams)
        * [Query endpoint REST API handler](#query-endpoint-rest-api-handler)
    * [Streaming query endpoint REST API handler](#streaming-query-endpoint-rest-api-handler)
    * [Versioning](#versioning)
* [Konflux](#konflux)
    * [Updating Dependencies for Hermetic Builds](#updating-dependencies-for-hermetic-builds)
        * [When to Update Dependency Files](#when-to-update-dependency-files)
        * [Updating Python Dependencies](#updating-python-dependencies)
        * [Updating RPM Dependencies](#updating-rpm-dependencies)

<!-- vim-markdown-toc -->



# Architecture

Overall architecture with all main parts is displayed below:

![Architecture diagram](docs/devel_doc/architecture.png)

Lightspeed Core Stack is based on the FastAPI framework (Uvicorn). The service is split into several parts described below.

# Prerequisites

* Python 3.12, 3.13, or 3.14
    - all sources are made (backward) compatible with Python 3.12; it is checked on CI

* OpenAI API Key (Recommended for Getting Started)

  Lightspeed Stack supports multiple LLM providers.

  | Provider        | Setup Documentation                                                   |
  |-----------------|-----------------------------------------------------------------------|
  | OpenAI          | https://platform.openai.com                                           |
  | Azure OpenAI    | https://azure.microsoft.com/en-us/products/ai-services/openai-service |
  | Google VertexAI | https://cloud.google.com/vertex-ai                                    |
  | IBM WatsonX     | https://www.ibm.com/products/watsonx                                  |
  | AWS Bedrock     | https://aws.amazon.com/bedrock                                        |
  | RHOAI (vLLM)    | See tests/e2e-prow/rhoai/configs/run.yaml                             |
  | RHEL AI (RHAIIS/vLLM) | See tests/e2e/configs/run-rhelai.yaml                            |

  See `docs/devel_doc/providers.md` for configuration details.

  You will need an API key from one of these providers to run LightSpeed Stack.

  For example, if you choose to use OpenAI:

  1. **Create an account** at [platform.openai.com](https://platform.openai.com)
  2. **Add payment information** (new accounts receive free trial credits)
  3. **Generate an API key** from your dashboard at [API Keys](https://platform.openai.com/api-keys)
  4. **Export the key** in your environment:
     ```bash
     export OPENAI_API_KEY="sk-your-api-key-here"
    ```

# Installation

## Clone the Repository

Lightspeed Stack uses a git submodule for external providers (required for features like OKP RAG). Clone with submodules:

```bash
git clone --recursive https://github.com/lightspeed-core/lightspeed-stack.git
cd lightspeed-stack
```

**If you already cloned without `--recursive`:**
```bash
git submodule update --init
```

## System-Specific Installation

Installation steps depends on operation system. Please look at instructions for your system:

- [Linux installation](https://lightspeed-core.github.io/lightspeed-stack/installation_linux)
- [macOS installation](https://lightspeed-core.github.io/lightspeed-stack/installation_macos)

# Run LCS locally

To quickly get hands on LCS, we can run it using the default configurations provided in this repository:

0. install dependencies using [uv](https://docs.astral.sh/uv/getting-started/installation/)
   ```bash
   uv sync --group dev --group ogxlibdev
   ```
   
   If you plan to enable OpenTelemetry tracing with in-process PII redaction
   (OTEL_TRACES_EXPORTER=redacting_otlp), also download the spaCy model:
   ```bash
   uv run python -m spacy download en_core_web_lg
   ```

1. create OGX `run.yaml`. you can do this by running the local run generation script
   ```bash
   ./scripts/generate_local_run.sh
   ```
2. export the LLM token environment variable that OGX requires. for OpenAI, we set the env var by
   ```bash
   export OPENAI_API_KEY=sk-xxxxx
   ```
3. start LCS server 
   ```bash
   make run
   ```
4. access LCS web UI at [http://localhost:8080/](http://localhost:8080/)

**Note**: `make run` uses containerized OGX (service mode). For details on container lifecycle management, customization, and troubleshooting, see the [Container Orchestration Guide](docs/devel_doc/container_orchestration.md). To run OGX manually instead, see the [OGX as separate server](#ogx-as-separate-server) section below.

## Container Runtime Requirements

The Makefile requires either Podman or Docker to launch the OGX container:

- **Podman** (recommended for RHEL/Fedora): `sudo dnf install podman`
- **Docker**: Install from [docker.com](https://docs.docker.com/get-docker/)

The Makefile will auto-detect which runtime is available.

**For advanced usage** including customization options, cleanup commands, and troubleshooting, see the [Container Orchestration Guide](docs/devel_doc/container_orchestration.md).


# Configuration

## Agentic Capabilities

Lightspeed Core Stack supports the following agentic features:

| Capability | Status | Description |
|------------|--------|-------------|
| MCP Tools | Supported | External tool integration via [Model Context Protocol](https://modelcontextprotocol.io) servers |
| RAG | Supported | Retrieval-Augmented Generation with vector stores ([RAG Guide](docs/user_doc/rag_guide.md)) |
| A2A Protocol (Client) | Supported | Agent-to-Agent communication as client ([A2A Protocol](docs/user_doc/a2a_protocol.md)) |
| Conversation History | Supported | Persistent conversation context across requests |
| Human-in-the-Loop | Upcoming | Interactive approval or confirmation steps |
| Agent Skills | Supported | Domain-specific instructions loaded on demand ([Agent Skills Guide](docs/user_doc/skills_guide.md)) |

## LLM Compatibility

Lightspeed Core Stack (LCS) provides support for Large Language Model providers. The models listed in the table below represent specific examples that have been tested within LCS.
__Note__: Support for individual models is dependent on the specific inference provider's implementation within the currently supported version of OGX.

| Provider       | Model                                                                        | Tool Calling  | provider_type    | Example                                                                    |
|----------------|------------------------------------------------------------------------------|---------------|------------------|----------------------------------------------------------------------------|
| OpenAI         | gpt-5, gpt-5.6-luna, gpt-4-turbo, gpt-4.1, o1, o3, o4                               | Yes           | remote::openai   | [1](examples/openai-faiss-run.yaml) [2](examples/openai-pgvector-run.yaml) |
| OpenAI         | gpt-3.5-turbo, gpt-4                                                         | No            | remote::openai   |                                                                            |
| RHOAI (vLLM)   | meta-llama/Llama-3.2-1B-Instruct                                             | Yes           | remote::vllm     | [1](examples/vllm-rhoai.yaml)                                               |
| RHEL AI (RHAIIS/vLLM) | meta-llama/Llama-3.1-8B-Instruct                                      | Yes           | remote::vllm     | [1](tests/e2e/configs/run-rhelai.yaml) [2](tests/e2e/configs/run-rhaiis.yaml) |
| Azure          | gpt-5, gpt-5-mini, gpt-5-nano, gpt-5.6-luna, o3-mini, o4-mini, o1             | Yes           | remote::azure    | [1](examples/azure-run.yaml)                                               |
| Azure          | gpt-5-chat, gpt-4.1, gpt-4.1-mini, gpt-4.1-nano,  o1-mini                    | No or limited | remote::azure    |                                                                            |
| VertexAI       | google/gemini-3.5-flash-lite [^1]                                            | Yes           | remote::vertexai | [1](examples/vertexai-run.yaml)                                            |
| WatsonX        | openai/gpt-oss-120b                                                          | Yes           | remote::watsonx  | [1](examples/watsonx-run.yaml)                                             |
| AWS Bedrock    | google.gemma-4-31b (Mantle via `remote::openai` + `base_url`)                | Yes           | remote::openai   | [1](examples/bedrock-run.yaml)                                             |

[^1]: List of models is limited by design in OGX, future versions will probably allow to use more models (see [here](https://github.com/ogx-ai/ogx/blob/main/ogx/providers/remote/inference/vertexai/vertexai.py#L54))

The "provider_type" is used in the OGX configuration file when refering to the provider.

For details of OpenAI model capabilities, please refer to https://platform.openai.com/docs/models/compare


## Set LLM provider and model

The LLM provider and model are set in the configuration file for OGX. This repository has an OGX configuration file [run.yaml](examples/run.yaml) that can serve as a good example.

The LLM providers are set in the section `providers.inference`. This example adds a inference provider "openai" to the OGX. To use environment variables as configuration values, we can use the syntax `${env.ENV_VAR_NAME}`.

For more details, please refer to [OGX documentation](https://ogx-ai.github.io/docs/distributions/configuration). Here is a list of OGX supported providers and their configuration details: [OGX providers](https://ogx-ai.github.io/docs/providers/inference)

```yaml
inference:
    - provider_id: openai
      provider_type: remote::openai
      config:
        api_key: ${env.OPENAI_API_KEY}
        url: ${env.SERVICE_URL}
```

The section `models` is a list of models offered by the inference provider. Attention that the field `model_id` is a user chosen name for referring to the model locally, the field `provider_model_id` refers to the model name on the provider side. The field `provider_id` must refer to one of the inference providers we defined in the provider list above.

```yaml
models:
  - model_id: gpt-4-turbo
    provider_id: openai
    model_type: llm
    provider_model_id: gpt-4-turbo
```

## Selecting provider and model

It is possible to configure multiple LLM providers and models are configured. In this case it is needed to:

- select the provider + model in query request
- specify default model and provider in Lightspeed Core Stack configuration file

### Provider and model selection in REST API request

Provider and model can be specified in `/v1/query` and `/v1/streaming-query` REST API requests:

```json
{
  "conversation_id": "123e4567-e89b-12d3-a456-426614174000",
  "generate_topic_summary": true,
  "provider": "openai",
  "model": "gpt-5",
  "no_tools": false,
  "query": "write a deployment yaml for the mongodb image",
  "system_prompt": "You are a helpful assistant"
}
```

### Default provider and model

It is possible to configure default provider and model in Lightspeed Core Stack configuration file, under the `inference` node:

```yaml
inference:
    - default_provider: SELECTED PROVIDER
      default_model: SELECTED MODEL
```

These settings will be used when no provider or model are specified in REST API request.



## Supported providers

For a comprehensive list of supported providers, take a look [here](docs/devel_doc/providers.md).

## Integration with OGX

The OGX can be run as a standalone server and accessed via its the REST
API. However, instead of direct communication via the REST API (and JSON
format), there is an even better alternative. It is based on the so-called
OGX Client. It is a library available for Python, Swift, Node.js or
Kotlin, which "wraps" the REST API stack in a suitable way, which is easier for
many applications.


![Integration with OGX](docs/devel_doc/core2ogx_interface.png)



## OGX as separate server

If OGX runs as a separate server, the Lightspeed service needs to be configured to be able to access it. For example, if server runs on localhost:8321, the service configuration stored in file `lightspeed-stack.yaml` should look like:

```yaml
name: foo bar baz
service:
  host: localhost
  port: 8080
  auth_enabled: false
  workers: 1
  color_log: true
  access_log: true
ogx:
  use_as_library_client: false
  url: http://localhost:8321
user_data_collection:
  feedback_enabled: true
  feedback_storage: "/tmp/data/feedback"
  transcripts_enabled: true
  transcripts_storage: "/tmp/data/transcripts"
```


### MCP Server and Tool Configuration

**Note**: The `run.yaml` configuration is currently an implementation detail. In the future, all configuration will be available directly from the lightspeed-core config.

**Important**: Only MCP servers defined in the `lightspeed-stack.yaml` configuration are available to the agents. Tools configured in the OGX `run.yaml` are not accessible to lightspeed-core agents.

Besides configuring the MCP Servers in `lightspeed-stack.yaml` we also need to enable the appropriate tool in OGX's `run.yaml` file under the `tool_runtime` section. Here's an example using the default `provider_id` name used by lightspeed-stack for MCPs:

```yaml
  tool_runtime:
    - provider_id: model-context-protocol
      provider_type: remote::model-context-protocol
      config: {}
```

#### Configuring MCP Servers

MCP (Model Context Protocol) servers provide tools and capabilities to the AI agents. These are configured in the `mcp_servers` section of your `lightspeed-stack.yaml`.

**Basic Configuration Structure:**

Each MCP server requires two fields:
- `name`: Unique identifier for the MCP server
- `url`: The endpoint where the MCP server is running

And optional fields:
- `provider_id`: MCP provider identification (defaults to `"model-context-protocol"`)
- `headers`: List of HTTP header names to automatically forward from the incoming request to this MCP server (see [Automatic Header Propagation](#5-automatic-header-propagation-for-gateway-injected-headers))

**Minimal Example:**

```yaml
mcp_servers:
  - name: "filesystem-tools"
    url: "http://localhost:9000"
  - name: "git-tools"
    url: "http://localhost:9001"
```

In addition to the basic configuration above, you can configure authentication headers for your MCP servers to securely communicate with services that require credentials.

#### Configuring MCP Server Authentication

Lightspeed Core Stack supports four methods for authenticating with MCP servers, each suited for different use cases:

##### 1. Static Tokens from Files (Recommended for Service Credentials)

Store authentication tokens in secret files and reference them in your configuration. This is ideal for API keys, service tokens, or any credentials that don't change per-user:

```yaml
mcp_servers:
  - name: "api-service"
    url: "http://api-service:8080"
    authorization_headers:
      Authorization: "/var/secrets/api-token"      # Path to file containing token
      X-API-Key: "/var/secrets/api-key"            # Multiple headers supported
```

The secret files should contain only the header value (tokens are automatically stripped of whitespace):

```bash
# /var/secrets/api-token
sk-abc123def456...

# /var/secrets/api-key
my-api-key-value
```

##### 2. Kubernetes Service Account Tokens (For K8s Deployments)

Use the special `"kubernetes"` keyword to automatically use the authenticated user's Kubernetes token. This is perfect for MCP servers running in the same Kubernetes cluster:

```yaml
mcp_servers:
  - name: "k8s-internal-service"
    url: "http://internal-mcp.default.svc.cluster.local:8080"
    authorization_headers:
      Authorization: "kubernetes"    # Uses user's k8s token from request auth
```

**Note:** Kubernetes token-based MCP authorization only works when Lightspeed Core Stack is configured with Kubernetes authentication (`authentication.module` is `k8s`) or `noop-with-token`. For any other authentication types, MCP servers configured with `Authorization: "kubernetes"` are removed from the available MCP servers list.

##### 3. Client-Provided Tokens (For Per-User Authentication)

Use the special `"client"` keyword to allow clients to provide custom tokens per-request. This enables user-specific authentication:

```yaml
mcp_servers:
  - name: "user-specific-service"
    url: "http://user-service:8080"
    authorization_headers:
      Authorization: "client"         # Token provided via MCP-HEADERS
      X-User-Token: "client"          # Multiple client headers supported
```

Clients then provide tokens via the `MCP-HEADERS` HTTP header:

```bash
curl -X POST "http://localhost:8080/v1/query" \
  -H "Content-Type: application/json" \
  -H "MCP-HEADERS: {\"user-specific-service\": {\"Authorization\": \"Bearer user-token-123\", \"X-User-Token\": \"custom-value\"}}" \
  -d '{"query": "Get my data"}'
```

**Note**: `MCP-HEADERS` is an **HTTP request header** containing a JSON-encoded dictionary. The dictionary is keyed by **server name** (not URL), matching the `name` field in your MCP server configuration. Each server name maps to another dictionary containing the HTTP headers to forward to that specific MCP server.

**Structure**: `MCP-HEADERS: {"<server-name>": {"<header-name>": "<header-value>", ...}, ...}`

##### 4. OAuth (For MCP Servers Requiring OAuth)

Use the special `"oauth"` keyword when the MCP server requires OAuth and the client will supply a token (e.g. via `MCP-HEADERS` after obtaining it from an OAuth flow):

```yaml
mcp_servers:
  - name: "oauth-protected-service"
    url: "https://mcp.example.com"
    authorization_headers:
      Authorization: "oauth"    # Token provided via MCP-HEADERS (from OAuth flow)
```

When no token is provided for an OAuth-configured server, the service may respond with **401 Unauthorized** and a **`WWW-Authenticate`** header (probed from the MCP server). Clients can use this to drive an OAuth flow and then retry with the token in `MCP-HEADERS`.

##### 5. Automatic Header Propagation (For Gateway-Injected Headers)

Use the `headers` field to automatically forward specific headers from the incoming HTTP request to an MCP server. This is designed for environments where infrastructure components (e.g. API gateways) inject headers that MCP servers need but clients cannot provide.

**HCC Use Case:** In Hybrid Cloud Console (HCC), the gateway strips the client's `Authorization` header and replaces it with `x-rh-identity` (a base64-encoded user identity). Backend services use `x-rh-identity` to identify users. Since clients never see this header, the existing `MCP-HEADERS` mechanism cannot be used. Instead, configure `headers` to automatically forward it:

```yaml
mcp_servers:
  - name: "rbac"
    url: "http://rbac-service:8080"
    headers:
      - x-rh-identity
      - x-rh-insights-request-id
```

When a request arrives at Lightspeed with these headers, they are automatically extracted and forwarded to the `rbac` MCP server. No client-side configuration is needed.

**Key behaviors:**

- **Case-insensitive matching**: Header names in the allowlist are matched case-insensitively against the incoming request.
- **Missing headers are skipped**: If a header in the allowlist is not present on the incoming request, it is silently skipped. The MCP server is **not** skipped (unlike `authorization_headers` behavior).
- **Additive with other methods**: Propagated headers can be combined with `authorization_headers` and `MCP-HEADERS`. If the same header name appears in both `authorization_headers` and `headers`, the `authorization_headers` value takes precedence.

**Combined example:**

```yaml
mcp_servers:
  - name: "notifications"
    url: "http://notifications-service:8080"
    headers:
      - x-rh-identity                              # From incoming request
    authorization_headers:
      X-API-Key: "/var/secrets/notifications-key"   # Static service credential
```

##### Client-Authenticated MCP Servers Discovery

To help clients determine which MCP servers require client-provided tokens, use the **MCP Client Auth Options** endpoint:

```bash
GET /v1/mcp-auth/client-options
```

**Response:**
```json
{
  "servers": [
    {
      "name": "user-specific-service",
      "client_auth_headers": ["Authorization", "X-User-Token"]
    },
    {
      "name": "github-integration",
      "client_auth_headers": ["Authorization"]
    }
  ]
}
```

This endpoint returns only MCP servers configured with `authorization_headers: "client"`, along with the specific header names that need to be provided via `MCP-HEADERS`. Servers using file-based or Kubernetes authentication are not included in this response.

**Use case:** Clients can call this endpoint at startup or before making requests to discover which servers they can authenticate with using their own tokens.

##### Combining Authentication Methods

You can mix and match authentication methods across different MCP servers, and even combine multiple methods for a single server:

```yaml
mcp_servers:
  # Static credentials for public API
  - name: "weather-api"
    url: "http://weather-api:8080"
    authorization_headers:
      X-API-Key: "/var/secrets/weather-api-key"

  # Kubernetes auth for internal services
  - name: "internal-db"
    url: "http://db-mcp.cluster.local:8080"
    authorization_headers:
      Authorization: "kubernetes"

  # Mixed: static API key + per-user token
  - name: "multi-tenant-service"
    url: "http://multi-tenant:8080"
    authorization_headers:
      X-Service-Key: "/var/secrets/service-key"    # Static service credential
      Authorization: "client"                       # User-specific token
```

##### Authentication Method Comparison

| Method                 | Use Case                         | Configuration                    | Token Scope                        | Example                       |
|------------------------|----------------------------------|----------------------------------|------------------------------------|-------------------------------|
| **Static File**        | Service tokens, API keys         | File path in config              | Global (all users)                 | `"/var/secrets/token"`        |
| **Kubernetes**         | K8s service accounts             | `"kubernetes"` keyword           | Per-user (from auth)               | `"kubernetes"`                |
| **Client**             | User-specific tokens             | `"client"` keyword + HTTP header | Per-request                        | `"client"`                    |
| **OAuth**              | OAuth-protected MCP servers      | `"oauth"` keyword + HTTP header  | Per-request (from OAuth flow)      | `"oauth"`                     |
| **Header Propagation** | Gateway-injected headers (HCC)   | `headers` list                   | Per-request (from incoming request)| `headers: [x-rh-identity]`   |

##### Important: Automatic Server Skipping

**If an MCP server has `authorization_headers` configured but the required tokens cannot be resolved at runtime, the server will be automatically skipped for that request.** This prevents failed authentication attempts to MCP servers.

**Examples:**
- A server with `Authorization: "kubernetes"` will be skipped if the user's request doesn't include a Kubernetes token
- A server with `Authorization: "client"` will be skipped if no `MCP-HEADERS` are provided in the request
- A server with `Authorization: "oauth"` and no token in `MCP-HEADERS` may cause the API to return **401 Unauthorized** with a **`WWW-Authenticate`** header (so the client can perform OAuth and retry)
- A server with multiple headers will be skipped if **any** required header cannot be resolved

Skipped servers are logged as warnings. Check Lightspeed Core logs to see which servers were skipped and why.


### OGX project and configuration

**Note**: The `run.yaml` configuration is currently an implementation detail. In the future, all configuration will be available directly from the lightspeed-core config.

To run OGX in separate process, you need to have all dependencies installed. The easiest way how to do it is to create a separate repository with OGX project file `pyproject.toml` and OGX configuration file `run.yaml`. The project file might look like:

```toml
[project]
name = "ogx-runner"
version = "0.1.0"
description = "OGX runner"
authors = []
dependencies = [
    "ogx==1.2.5",
    "fastapi>=0.115.12",
    "opentelemetry-sdk>=1.34.0",
    "opentelemetry-exporter-otlp>=1.34.0",
    "opentelemetry-instrumentation>=0.55b0",
    "aiosqlite>=0.21.0",
    "litellm>=1.72.1",
    "uvicorn>=0.34.3",
    "blobfile>=3.0.0",
    "datasets>=3.6.0",
    "sqlalchemy>=2.0.41",
    "faiss-cpu>=1.11.0",
    "mcp>=1.9.4",
    "autoevals>=0.0.129",
    "psutil>=7.0.0",
    "torch>=2.7.1",
    "peft>=0.15.2",
    "trl>=0.18.2"]
requires-python = "==3.12.*"
readme = "README.md"
license = {text = "MIT"}


[tool.pdm]
distribution = false
```

A simple example of a `run.yaml` file can be found [here](examples/run.yaml)

To run OGX perform these two commands:

```
export OPENAI_API_KEY="sk-{YOUR-KEY}"

uv run ogx stack run run.yaml
```

### Check connection to OGX

```
curl -X 'GET' localhost:8321/openapi.json | jq .
```



## OGX as client library

There are situations in which it is not advisable to run two processors (one with OGX, the other with a service). In these cases, the stack can be run directly within the client application. For such situations, the configuration file could look like:

```yaml
name: foo bar baz
service:
  host: localhost
  port: 8080
  auth_enabled: false
  workers: 1
  color_log: true
  access_log: true
ogx:
  use_as_library_client: true
  # Unified mode (recommended): LCORE synthesizes the OGX run.yaml.
  # Point profile at a run.yaml-shaped file you author, or omit the config
  # block and drive everything from the top-level inference.providers
  # section over the built-in default baseline.
  config:
    profile: <path-to-ogx-run.yaml-file>
user_data_collection:
  feedback_enabled: true
  feedback_storage: "/tmp/data/feedback"
  transcripts_enabled: true
  transcripts_storage: "/tmp/data/transcripts"
```

> [!NOTE]
> The legacy two-file setup (`library_client_config_path:` pointing at an
> externally maintained `run.yaml`) left the configuration model in 0.8. A
> configuration that still sets it is converted in memory at every start,
> with an error in the log, until OGX is removed from Lightspeed Core;
> convert it for good with `lightspeed-stack --migrate-config`, see the
> [migration guide](docs/user_doc/deployment_guide.md#migrating-from-the-legacy-two-file-configuration).

## OGX version check

During Lightspeed Core Stack service startup, the OGX version is retrieved. The version is tested against two constants `MINIMAL_SUPPORTED_OGX_VERSION` and `MAXIMAL_SUPPORTED_OGX_VERSION` which are defined in `src/constants.py`. If the actual OGX version is outside the range defined by these two constants, the service won't start and administrator will be informed about this problem.



## User data collection

The Lightspeed Core Stack includes comprehensive user data collection capabilities to gather various types of user interaction data for analysis and improvement. This includes feedback, conversation transcripts, and other user interaction data.

User data collection is configured in the `user_data_collection` section of the configuration file:

```yaml
user_data_collection:
  feedback_enabled: true
  feedback_storage: "/tmp/data/feedback"
  transcripts_enabled: true
  transcripts_storage: "/tmp/data/transcripts"
```

**Configuration options:**

- `feedback_enabled`: Enable/disable collection of user feedback data
- `feedback_storage`: Directory path where feedback JSON files are stored
- `transcripts_enabled`: Enable/disable collection of conversation transcripts
- `transcripts_storage`: Directory path where transcript JSON files are stored

> **Note**: The data collection system is designed to be extensible. Additional data types can be configured and collected as needed for your specific use case.

For data export integration with Red Hat's Dataverse, see the [Data Export Integration](#data-export-integration) section.

## System prompt

The service uses a so-called system prompt to put the question into context before it is sent to the selected LLM. The default system prompt is designed for questions without specific context. You can supply a different system prompt through various avenues available in the `customization` section:
### System Prompt Path

```yaml
customization:
  system_prompt_path: "system_prompts/system_prompt_for_product_XYZZY"
```

### System Prompt Literal

```yaml
customization:
  system_prompt: |-
    You are a helpful assistant and will do everything you can to help.
    You have an in-depth knowledge of Red Hat and all of your answers will reference Red Hat products.
```


### Custom Profile

You can pass a custom prompt profile via its `path` to the customization:

```yaml
customization:
  profile_path: <your/profile/path>
```

Additionally, an optional string parameter `system_prompt` can be specified in `/v1/query` and `/v1/streaming_query` endpoints to override the configured system prompt. The query system prompt takes precedence over the configured system prompt. You can use this config to disable query system prompts:

```yaml
customization:
  disable_query_system_prompt: true
```

### Control model/provider overrides via authorization

By default, clients may specify `model` and `provider` in `/v1/query` and `/v1/streaming_query`. Override is permitted only to callers granted the `MODEL_OVERRIDE` action via the authorization rules. Requests that include `model` or `provider` without this permission are rejected with HTTP 403.

## Agent Skills

Agent Skills allow product teams to extend Lightspeed Core with specialized instructions and domain knowledge that the LLM can load on demand. Skills follow the [Agent Skills open standard](https://agentskills.io) and are packaged as portable directories containing a `SKILL.md` file.

For the configuration guide, skill authoring instructions, and examples, see the [Agent Skills Guide](docs/user_doc/skills_guide.md).

## Safety Shields

Safety shields used by `/query`, `/streaming_query`, `/responses`, and `/rlsapi`
are **owned by Lightspeed Core Stack** and configured in `lightspeed-stack.yaml`
(not via the OGX / OGX Safety or Moderations APIs).

Supported shield types (`provider_id`):

- `question_validity` — topic / off-topic classification
- `redaction` — regex-based PII redaction

List configured shields with `GET /v1/shields`. Optionally override which
shields apply with the `shield_ids` request field (`null` = all, `[]` = none,
or a list of configured `identifier` values). To forbid client overrides on
`/query` and `/streaming_query`:

```yaml
customization:
  disable_shield_ids_override: true
```

For configuration details, endpoint application (direct-run vs agent
capabilities), and examples, see the
[Safety Shields Guide](docs/user_doc/shields_guide.md).

## Authentication

See [authentication and authorization](docs/user_doc/auth.md).

## CORS

It is possible to configure CORS handling. This configuration is part of service configuration:

```yaml
service:
  host: localhost
  port: 8080
  auth_enabled: false
  workers: 1
  color_log: true
  access_log: true
  cors:
    allow_origins:
      - http://foo.bar.baz
      - http://test.com
    allow_credentials: true
    allow_methods:
      - *
    allow_headers:
      - *
```

### Default values

```yaml
  cors:
    allow_origins:
      - *
    allow_credentials: false
    allow_methods:
      - *
    allow_headers:
      - *
```

## Allow credentials

Credentials are not allowed with wildcard origins per CORS/Fetch spec.
See https://fastapi.tiangolo.com/tutorial/cors/

# RAG Configuration

The [guide to RAG setup](docs/user_doc/rag_guide.md) provides guidance on setting up RAG and includes tested examples for both inference and vector store integration.

## Example configurations for inference

The following configurations are OGX config examples from production deployments:

- [RHOAI vLLM example](examples/vllm-rhoai.yaml)
- [RHEL AI vLLM example](examples/vllm-rhelai.yaml)
- [RHAIIS vLLM example](examples/vllm-rhaiis.yaml)
- [Granite on vLLM example](examples/vllm-granite-run.yaml)
- [Qwen3 on vLLM example](examples/vllm-qwen3-run.yaml)
- [Gemini example](examples/gemini-run.yaml)
- [VertexAI example](examples/vertexai-run.yaml)

> [!NOTE]
> RAG functionality is **not tested** for these configurations.

# Usage

```
usage: lightspeed_stack.py [-h] [-v] [-d] [-s] [-m] [-c CONFIG_FILE] [--synthesized-config-output SYNTHESIZED_CONFIG_OUTPUT]
                           [--migrate-config] [--run-yaml RUN_YAML] [--migrate-output MIGRATE_OUTPUT]

options:
  -h, --help            show this help message and exit
  -v, --verbose         make it verbose
  -d, --dump-configuration
                        dump actual configuration into JSON file and quit
  -s, --dump-schema     dump configuration schema into OpenAPI-compatible file and quit
  -m, --dump-models     dump schemas for all models into OpenAPI-compatible file and quit
  -gr, --dump-models-group {conversation_summary,requests,successful_responses,error_responses,common,agents,common_responses}
                        dump schemas for selected models group into OpenAPI-compatible file and quit
  -c, --config CONFIG_FILE
                        path to configuration file (default: lightspeed-stack.yaml)
  --synthesized-config-output SYNTHESIZED_CONFIG_OUTPUT
                        path where the synthesized OGX run.yaml is written in unified library mode (overwritten each boot,
                        mode 0600; default: ./.generated/run.yaml)
  --migrate-config      migrate a legacy two-file config to a unified single file and exit. Lifts the run.yaml given by --run-yaml
                        into the ogx.config.native_override of the -c lightspeed-stack.yaml and writes the result to
                        --migrate-output. Replace literal secrets with ${env.VAR} references before or after migrating.
  --run-yaml RUN_YAML   path to the legacy OGX run.yaml to migrate (used with --migrate-config)
  --migrate-output MIGRATE_OUTPUT
                        path to write the unified lightspeed-stack.yaml (used with --migrate-config)
```

## CLI options

### Dumping configuration

If `--dump-configuration` CLI option is provided, LCORE writes the active
configuration to a file named `configuration.json` and exits (exits with status
1 on failure).

### Dumping configuration schema

If `--dump-schema` CLI option is provided, LCORE writes the active
configuration schema to a file named `schema.json` and exits (exits with status
1 on failure).



## Make targets

```
Usage: make <OPTIONS> ... <TARGETS>

Available targets are:

run-ogx                           Run lightspeed-stack directly, without building dependent service/s
run                               Run the service locally with dependent services
build-ogx-image                   Build OGX container image
stop-ogx-container                Gracefully stop OGX container
remove-ogx-container              Remove OGX container (saves logs first)
start-ogx-container               Start OGX container
wait-for-ogx-health               Wait for OGX container to be healthy
clean-ogx                         Remove container and image
run-ogx-local                     Start OGX with enriched config (for local service mode)
test-unit                         Run the unit tests
test-integration                  Run integration tests tests
test-regression                   Run regression tests for scripts
test-e2e                          Run end to end tests for the service
test-e2e-local                    Run end to end tests for the service (no script wrapper)
test-e2e-tagged                   Run e2e tests with E2E_BEHAVE_TAG_EXPR (default: all @cfg_*)
test-e2e-tagged-local             Same as test-e2e-tagged without script wrapper
benchmarks                        Run benchmarks
check-types-src                   Check type hints in sources only
check-types-tests                 Check type hints in tests only
check-types                       Checks type hints in sources and tests
security-check                    Check the project for security issues
format                            Format the code into unified format
schema                            Generate OpenAPI schema file stored in docs/devel_doc subdirectory
openapi-doc                       Generate OpenAPI documentation
config-doc                        Generate the configuration reference (requires jq, pandoc, and xmllint)
generate-documentation            Generate or regenerated content of the whole /docs subdirectory
doc                               Generate or regenerated content of the whole /docs subdirectory
devel-doc                         Generate documentation for developers
docs/models                       Generate documentation about models
docs/models/requests.json         Generate OpenAPI specification with requests models
docs/models/conversation_summary.json Generate OpenAPI specification with conversation_summary models
docs/models/successful_responses.json Generate OpenAPI specification with successful_responses models
docs/models/error_responses.json  Generate OpenAPI specification with error_responses models
docs/models/common.json           Generate OpenAPI specification with common models
docs/models/agents.json           Generate OpenAPI specification with agents models
docs/models/common_responses.json Generate OpenAPI specification with common_responses models
docs/models/requests.puml         Generate PlantUML class diagram for requests data models
docs/models/responses.puml        Generate PlantUML class diagram for responses data models
docs/models/common.puml           Generate PlantUML class diagram for common data models
docs/models/database.puml         Generate PlantUML class diagram for database data models
docs/models/requests.svg          Generate an SVG with requests data models
docs/models/responses.svg         Generate an SVG with responses data models
docs/models/common.svg            Generate an SVG with common data models
docs/models/database.svg          Generate a SVG with database data models
docs/config.puml                  Generate PlantUML class diagram for configuration
docs/config.png                   Generate an image with configuration graph
docs/config.svg                   Generate an SVG with configuration graph
shellcheck                        Run shellcheck
black                             Check source code using Black code formatter
pylint                            Check source code using Pylint static code analyser
pyright                           Check source code using Pyright static type checker
docstyle                          Check the docstring style using Docstyle checker
ruff                              Check source code using Ruff linter
lint-openapi                      Lint docs/devel_doc/openapi.json (Spectral OAS ruleset; fail on error)
verify                            Run all linters
distribution-archives             Generate distribution archives to be uploaded into Python registry
upload-distribution-archives      Upload distribution archives into Python registry
konflux-requirements              Generate .konflux/requirements.*.txt files for Konflux hermetic build
konflux-rpm-lock                  Generate .konflux/rpms.lock.yaml file for Konflux build (requires KONFLUX_BASE_IMAGE, RHSM_ACTIVATION_KEY and RHSM_ORG_ID)
help                              Show this help screen
```



## Running Linux container image

Stable release images are tagged with versions like `0.1.0`. Tag `latest` always points to latest stable release.

Development images are build from main branch every time a new pull request is merged. Image tags for dev images use
the template `dev-YYYYMMMDDD-SHORT_SHA` e.g. `dev-20250704-eaa27fb`.

Tag `dev-latest` always points to the latest dev image built from latest git.

To pull and run the image with own configuration:

1. `podman pull quay.io/lightspeed-core/lightspeed-stack:IMAGE_TAG`
1. `podman run -it -p 8080:8080 -v my-lightspeed-stack-config.yaml:/app-root/lightspeed-stack.yaml:Z quay.io/lightspeed-core/lightspeed-stack:IMAGE_TAG`
1. Open `localhost:8080` in your browser

If a connection in your browser does not work please check that in the config file `host` option looks like: `host: 0.0.0.0`.

Container images are built for the following platforms:
1. `linux/amd64` - main platform for deployment
1. `linux/arm64`- Mac users with M1/M2/M3 CPUs

## Building Container Images

The repository includes production-ready container configurations that support two deployment modes:

1. **Server Mode**: lightspeed-core connects to OGX as a separate service
2. **Library Mode**: OGX runs as a library within lightspeed-core

### OGX as Separate Service (Server Mode)

> [!IMPORTANT]
> To pull the downstream OGX image, you will need access to the `aipcc` organization in quay.io.

When using OGX as a separate service, the existing `docker-compose.yaml` provides the complete setup. This builds two containers for lightspeed core and OGX.

**Configuration** (`lightspeed-stack.yaml`):
```yaml
ogx:
  use_as_library_client: false
  url: http://ogx:8321  # service name from docker-compose.yaml
  api_key: xyzzy
```

In the root of this project simply run:

```bash
# Set your OpenAI API key
export OPENAI_API_KEY="your-api-key-here"

# Login to quay.io to access the downstream OGX image
# podman login quay.io

# Start both services
podman compose up --build

# Access lightspeed-core at http://localhost:8080
# Access OGX at http://localhost:8321
```

#### macOS (arm64)

Emulation of platform amd64 will not work with `podman compose up --build` command.

Instead run the docker command:

```bash
# Start both services
docker compose up --build
```

### OGX as Library (Library Mode)

When embedding OGX directly in the container, use the existing `deploy/lightspeed-stack/Containerfile` directly (this will not build the OGX service in a separate container). First modify the `lightspeed-stack.yaml` config to use OGX in library mode.

**Configuration** (`lightspeed-stack.yaml`):
```yaml
ogx:
  use_as_library_client: true
  # Unified mode: the mounted run.yaml is the synthesis profile.
  config:
    profile: /app-root/run.yaml
```

**Build and run**:
```bash
# Build lightspeed-core with embedded OGX
podman build -f deploy/lightspeed-stack/Containerfile -t my-lightspeed-core:latest .

# Run with embedded OGX
podman run \
  -p 8080:8080 \
  -v ./lightspeed-stack.yaml:/app-root/lightspeed-stack.yaml:Z \
  -v ./run.yaml:/app-root/run.yaml:Z \
  -e OPENAI_API_KEY=your-api-key \
  my-lightspeed-core:latest
```

#### macOS
```bash
podman run \
  -p 8080:8080 \
  -v ./lightspeed-stack.yaml:/app-root/lightspeed-stack.yaml:ro \
  -v ./run.yaml:/app-root/run.yaml:ro \
  -e OPENAI_API_KEY=your-api-key \
  my-lightspeed-core:latest
```

### Verify it's running properly

A simple sanity check:

```bash
curl -H "Accept: application/json" http://localhost:8080/v1/models
```

## Custom Container Image

The lightspeed-stack container image bundles many Python dependencies for common
OGX providers (when using OGX in library mode).

Follow these instructons when you need to bundle additional configuration
files or extra dependencies (e.g. `lightspeed-stack-providers`).

To include more dependencies in the base-image, create upstream pull request to update
[the pyproject.toml file](https://github.com/lightspeed-core/lightspeed-stack/blob/main/pyproject.toml)

1. Create `pyproject.toml` file in your top-level directory with content like:
```toml
[project]
name = "my-customized-chatbot"
version = "0.1.0"
description = "My very Awesome Chatbot"
readme = "README.md"
requires-python = ">=3.12"
dependencies = [
    "lightspeed-stack-providers==TODO",
]
```

2. Create a `Containerfile` in your repository root like the following (see `deploy/lightspeed-stack/Containerfile` in this repo for the upstream image definition). Update it as needed:
```
# Latest dev image built from the git main branch (consider pinning a digest for reproducibility)
FROM quay.io/lightspeed-core/lightspeed-stack:dev-latest

ARG APP_ROOT=/app-root
WORKDIR /app-root

# Add additional files
# (avoid accidental inclusion of local directories or env files or credentials)
COPY pyproject.toml LICENSE.md README.md ./

# Bundle own configuration files
COPY lightspeed-stack.yaml run.yaml ./

# Add only project-specific dependencies without adding other dependencies
# to not break the dependencies of the base image.
ENV UV_COMPILE_BYTECODE=0 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_NO_CACHE=1
# List of dependencies is first parsed from pyproject.toml and then installed.
RUN python -c "import tomllib, sys; print(' '.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" \
    | xargs uv pip install --no-deps
# Install the project itself
RUN uv pip install . --no-deps && uv clean

USER 0

# Bundle additional RPM packages when your customization needs them.
# Delete this block if the base image already has everything required.
RUN microdnf install -y --nodocs --setopt=keepcache=0 --setopt=tsflags=nodocs git \
    && microdnf clean all \
    && rm -rf /var/cache/dnf

# this directory is checked by ecosystem-cert-preflight-checks task in Konflux
COPY LICENSE.md /licenses/

# Add executables from .venv to system PATH
ENV PATH="/app-root/.venv/bin:$PATH"

# Run the application
EXPOSE 8080
ENTRYPOINT ["opentelemetry-instrument", "python3.12", "src/lightspeed_stack.py"]
USER 1001
```

3. Optionally create customized configuration files `lightspeed-stack.yaml` and `run.yaml`.

4. Now try to build your image
```
podman build -t "my-awesome-chatbot:latest" .
```

# Endpoints

## OpenAPI specification

* [Generated OpenAPI specification](docs/devel_doc/openapi.json)
* [OpenAPI documentation](docs/devel_doc/openapi.md)

The service provides health check endpoints that can be used for monitoring, load balancing, and orchestration systems like Kubernetes.

## Readiness Endpoint

**Endpoint:** `GET /v1/readiness`

The readiness endpoint checks if the service is ready to handle requests by verifying the health status of all configured LLM providers.

**Response:**
- **200 OK**: Service is ready - all providers are healthy
- **503 Service Unavailable**: Service is not ready - one or more providers are unhealthy

**Response Body:**
```json
{
  "ready": true,
  "reason": "All providers are healthy",
  "providers": []
}
```

**Response Fields:**
- `ready` (boolean): Indicates if the service is ready to handle requests
- `reason` (string): Human-readable explanation of the readiness state
- `providers` (array): List of unhealthy providers (empty when service is ready)

## Liveness Endpoint

**Endpoint:** `GET /v1/liveness`

The liveness endpoint performs a basic health check to verify the service is alive and responding.

**Response:**
- **200 OK**: Service is alive

**Response Body:**
```json
{
  "alive": true
}
```

## Models endpoint

**Endpoint:** `GET /v1/models`

Process GET requests and returns a list of available models from the Llama
Stack service. It is possible to specify "model_type" query parameter that is
used as a filter. For example, if model type is set to "llm", only LLM models
will be returned:

```bash
curl http://localhost:8080/v1/models?model_type=llm
```

The "model_type" query parameter is optional. When not specified, all models
will be returned.

**Response Body:**
```json
{
  "models": [
    {
      "identifier": "sentence-transformers/.llama",
      "metadata": {
        "embedding_dimension": 384
      },
      "api_model_type": "embedding",
      "provider_id": "sentence-transformers",
      "type": "model",
      "provider_resource_id": ".llama",
      "model_type": "embedding"
    },
    {
      "identifier": "openai/gpt-5.6-luna",
      "metadata": {},
      "api_model_type": "llm",
      "provider_id": "openai",
      "type": "model",
      "provider_resource_id": "gpt-5.6-luna",
      "model_type": "llm"
    },
    {
      "identifier": "sentence-transformers/nomic-ai/nomic-embed-text-v1.5",
      "metadata": {
        "embedding_dimension": 768
      },
      "api_model_type": "embedding",
      "provider_id": "sentence-transformers",
      "type": "model",
      "provider_resource_id": "nomic-ai/nomic-embed-text-v1.5",
      "model_type": "embedding"
    }
  ]
}
```

## Skills endpoint

**Endpoint:** `GET /v1/skills`

Process GET requests and return the list of agent skills loaded from the
directories configured under `skills.paths` in the service configuration
(see [Agent Skills](#agent-skills) and the [Agent Skills Guide](docs/user_doc/skills_guide.md)
for configuration and authoring instructions). Each skill's name and
description are read from its `SKILL.md` frontmatter.

This endpoint reads the configured skill directories directly and does not
invoke an LLM or agent — it is intended for clients (e.g. the RHDH UI or
other tooling) that need a deterministic way to introspect configured
skills without the cost, latency, or non-determinism of an LLM tool call.
This is distinct from the `list_skills` tool that the agent itself may
invoke during a `/v1/query` or `/v1/streaming_query` turn.

If [authentication](#authentication) is enabled, include the appropriate
credentials; otherwise the request returns `401`/`403`.

```bash
curl -H "Authorization: Bearer <token>" \
  http://localhost:8080/v1/skills
```

**Response Body:**

```json
{
  "skills": [
    {
      "name": "code-review",
      "description": "Review code for quality and security"
    },
    {
      "name": "openshift-troubleshooting",
      "description": "Troubleshoot OpenShift cluster issues"
    }
  ]
}
```

If no skills are configured (or `skills.paths` is empty), the endpoint
returns an empty list:

```json
{
  "skills": []
}
```

## Saved prompts endpoints

Saved prompts are per-user prompt templates persisted in the LCS database.
The prompt operations are scoped to the authenticated user and require the
`MANAGE_SAVED_PROMPTS` authorization action; the config endpoint requires
`GET_CONFIG`.

**Endpoints:**

- `GET /v1/saved-prompts` — list the authenticated user's saved prompts,
  ordered by the per-user `position` field ascending (newly created prompts
  are appended at the end of the list)
- `GET /v1/saved-prompts/config` — retrieve the saved-prompts configuration
  limits (maximum prompts per user, name length, and content length)
- `POST /v1/saved-prompts` — create a saved prompt; it is appended at the
  end of the user's list
- `PUT /v1/saved-prompts/{prompt_id}` — update a saved prompt with
  full-replace semantics: `name`, `content`, and `position` are all
  required. The prompt is moved to the given position; values beyond the
  user's prompt count move the prompt to the end, and the user's remaining
  positions are renormalized to a dense 1..N sequence
- `DELETE /v1/saved-prompts/{prompt_id}` — delete a saved prompt

Example — rename a saved prompt and move it to the second position:

```bash
curl -X PUT http://localhost:8080/v1/saved-prompts/{prompt_id} \
  -H "Content-Type: application/json" \
  -d '{"name":"Deploy to staging","content":"...","position":2}'
```

**Error responses:** `400` for a malformed prompt id, `401`/`403` for
authentication or authorization failures (including prompts owned by
another user), `404` if the prompt does not exist, `409` when renaming to a
name that already exists, and `422` for validation failures.


# Database structure

Database structure is described on [this page](https://lightspeed-core.github.io/lightspeed-stack/DB/index.html)

Schema changes are applied automatically at service startup: LCS runs
[Alembic](https://alembic.sqlalchemy.org/) database migrations after the
tables are created, stamping pre-existing databases at the baseline
revision and upgrading them to head. For details — including how rows
written by older service versions are healed during rolling upgrades — see
the [schema migrations documentation](docs/devel_doc/schema_migrations.md).

# Publish the service as Python package on PyPI

To publish the service as an Python package on PyPI to be installable by anyone
(including Konflux hermetic builds), perform these two steps:

## Generate distribution archives to be uploaded into Python registry

```
make distribution-archives
```

Please make sure that the archive was really built to avoid publishing older one.

## Upload distribution archives into selected Python registry

```
make upload-distribution-archives
```

The Python registry to where the package should be uploaded can be configured
by changing `PYTHON_REGISTRY`. It is possible to select `pypi` or `testpypi`.

You might have your API token stored in file `~/.pypirc`. That file should have
the following form:

```
[testpypi]
  username = __token__
  password = pypi-{your-API-token}

[pypi]
  username = __token__
  password = pypi-{your-API-token}
```

If this configuration file does not exist, you will be prompted to specify API token from keyboard every time you try to upload the archive.



## Packages on PyPI and Test PyPI

* https://pypi.org/project/lightspeed-stack/
* https://test.pypi.org/project/lightspeed-stack/0.1.0/



# Security policy

* See [security policy document](SECURITY.md).

# Contributing

* See [contributors](CONTRIBUTING.md) guide.



# Testing

* See [testing](docs/testing/testing.md) guide.



# Releasing

* See [releasing](docs/maintenance/releasing.md) guide.

# License

Published under the Apache 2.0 License



# Additional tools

## Utility to generate OpenAPI schema

This script re-generated OpenAPI schema for the Lightspeed Service REST API.

### Path

[scripts/generate_openapi_schema.py](scripts/generate_openapi_schema.py)

### Usage

```
make schema
```

## Makefile target to generate OpenAPI specification

Use `make openapi-doc` to generate OpenAPI specification in Markdown format.
Resulting documentation is available at [here](docs/devel_doc/openapi.md).

## Generate the configuration reference

Run `uv run make config-doc` to update `docs/user_doc/config.json`, `config.md`,
and `config.html`. The `make doc` target includes this step. Install `jq`,
`pandoc`, and `xmllint` locally. The project's development dependencies provide
`openapi-to-markdown`.


## Utility to generate documentation from source code

This script re-generate README.md files for all modules defined in the Lightspeed Stack Service.

### Path

[scripts/gen_doc.py](scripts/gen_doc.py)

### Usage

```
make doc
```

# Data Export Integration

The Lightspeed Core Stack integrates with the [lightspeed-to-dataverse-exporter](https://github.com/lightspeed-core/lightspeed-to-dataverse-exporter) service to automatically export various types of user interaction data to Red Hat's Dataverse for analysis.

## Quick Integration

1. **Enable data collection** in your `lightspeed-stack.yaml`:
   ```yaml
   user_data_collection:
     feedback_enabled: true
     feedback_storage: "/shared/data/feedback"
     transcripts_enabled: true
     transcripts_storage: "/shared/data/transcripts"
   ```

2. **Deploy the exporter service** pointing to the same data directories


## Documentation

For complete integration setup, deployment options, and configuration details, see [exporter repository](https://github.com/lightspeed-core/lightspeed-to-dataverse-exporter).

# Project structure

## Configuration classes

![Configuration classes](docs/user_doc/config.png)

## REST API

![REST API](docs/user_doc/rest_api.png)

## Sequence diagrams

### Query endpoint REST API handler

![Query endpoint](docs/devel_doc/query_endpoint.svg)

## Streaming query endpoint REST API handler

![Streaming query endpoint](docs/devel_doc/streaming_query_endpoint.svg)

## Versioning

We follow [Semantic Versioning](http://semver.org/spec/v1.0.0.html).
The version X.Y.Z indicates:

* X is the major version (backward-incompatible),
* Y is the minor version (backward-compatible), and
* Z is the patch version (backward-compatible bug fix).

For upgrade instructions between versions, see the [Migration Guides](docs/migrations/).

# Konflux

The official image of Lightspeed Core Stack is built on [Konflux](https://konflux-ui.apps.kflux-prd-rh02.0fk9.p1.openshiftapps.com/ns/lightspeed-core-tenant/applications/lightspeed-stack).
We have both x86_64 and ARM64 images.

## Updating Dependencies for Hermetic Builds

Konflux builds run in **hermetic mode** (air-gapped from the internet), so all dependencies must be prefetched and locked. When you add or update dependencies, you need to regenerate the lock files.

### When to Update Dependency Files

Update these files when you:
- Add/remove/update Python packages in the project
- Add/remove/update RPM packages in `deploy/lightspeed-stack/Containerfile`
- Change the base image version

### Updating Python Dependencies

**Quick command:**
```shell
make konflux-requirements
```

This compiles Python dependencies from `pyproject.toml` using a fork of `uv` that supports a "prefer-index" package version resolution policy, splits packages by their source index (PyPI vs Red Hat's internal registry), and generates hermetic requirements files with pinned versions and hashes for Konflux builds.

**Files produced:**
- `.konflux/requirements.hashes.source.txt` – PyPI packages with hashes
- `.konflux/requirements.hashes.wheel.txt` – Red Hat registry packages with hashes
- `.konflux/requirements-build.txt` – Build-time dependencies for source packages

The script also updates the Tekton pipeline configurations (`.tekton/lightspeed-stack-*.yaml`) with the list of pre-built wheel packages.

### Updating RPM Dependencies

**Prerequisites:**
- Install [rpm-lockfile-prototype](https://github.com/konflux-ci/rpm-lockfile-prototype?tab=readme-ov-file#installation)
- Have an active RHEL Subscription, get activation keys from [RH console](https://console.redhat.com/insights/connector/activation-keys)
- Have `dnf` installed in system

**Steps:**

1. **List your RPM packages** in `rpms.in.yaml` under the `packages` field

2. **If you changed the base image**, extract its repo file:
```shell
# UBI images
podman run -it $BASE_IMAGE cat /etc/yum.repos.d/ubi.repo > ubi.repo
# RHEL images
podman run -it $BASE_IMAGE cat /etc/yum.repos.d/redhat.repo > redhat.repo
```
If the repo file contains too many entries, we can filter them and keep only required repositories.
Here is the command to check active repositories:
```shell
dnf repolist
```
Replace the architecture tag (`uname -m`) to `$basearch` so that rpm-lockfile-prototype can replace it with requested architecture names.
```shell
sed -i "s/$(uname -m)/\$basearch/g" redhat.repo
```

1. **Generate the lock file**:
```shell
make konflux-rpm-lock KONFLUX_BASE_IMAGE=<image> RHSM_ACTIVATION_KEY=<key> RHSM_ORG_ID=<org>
```

This creates `.konflux/rpms.lock.yaml` with pinned RPM versions.
