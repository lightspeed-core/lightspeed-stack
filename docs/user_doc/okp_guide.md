# OKP Deployment and Configuration Guide

This document explains how to deploy the Offline Knowledge Portal (OKP) as a
RAG source and configure Lightspeed Stack to search it. You will:

* Deploy and verify the OKP service (MCP `search`)
* Configure Lightspeed Stack for OKP (inline or tool RAG)
* Install dependencies and launch Lightspeed Stack
* Confirm the stack with a sample query

For general RAG concepts and BYOK vector stores, see the
[RAG Configuration Guide](rag_guide.md).

---

## Table of Contents

* [Introduction](#introduction)
* [Prerequisites](#prerequisites)
* [Step 1: Launch OKP](#step-1-launch-okp)
* [Step 2: Install Dependencies and Set Environment Variables](#step-2-install-dependencies-and-set-environment-variables)
  * [EnMaaS (OpenAI-compatible remote LLM)](#enmaas-openai-compatible-remote-llm)
* [Step 3: Configure Lightspeed Stack](#step-3-configure-lightspeed-stack)
  * [Offline vs online document URLs](#offline-vs-online-document-urls)
  * [Product filters](#product-filters)
* [Step 4: Launch Lightspeed Stack](#step-4-launch-lightspeed-stack)
* [Step 5: Verify the Stack](#step-5-verify-the-stack)

---

## Introduction

OKP (Offline Knowledge Portal) is a **Knowledge** source. Lightspeed Stack
calls the OKP MCP `search` tool at `{rhokp_url}/mcp`. It does not query Solr,
does not use `vector_io`, and does not register OKP as an agent `mcp_servers`
entry.

OKP supports both **inline RAG** (context injected before the LLM request) and
**tool RAG** (the model calls `search_knowledge`; the public query response
still names that call `file_search` / `file_search_call`). This guide walks
through deploying the OKP container, configuring Lightspeed Stack, and
checking that queries return `rag_chunks` and `referenced_documents`.

The MCP `search` tool always uses the server's hybrid ranking (keyword match
plus semantic rerank). Lightspeed Stack does not send a search-mode argument.

---

## Prerequisites

* [lightspeed-stack repository](https://github.com/lightspeed-core/lightspeed-stack) cloned
* [Podman](https://podman.io/) (or Docker) to run the OKP image
* [uv](https://docs.astral.sh/uv/) for Python dependency management
* An API key for your LLM backend (OpenAI or an OpenAI-compatible gateway such as
  EnMaaS)

---

## Step 1: Launch OKP

Start the OKP service with Podman or Docker:

**Using Podman:**

```bash
podman login registry.redhat.io
podman run --rm -d -p 8081:8080 registry.redhat.io/offline-knowledge-portal/rhokp-rhel9:latest
```

**Using Docker:**

```bash
docker login registry.redhat.io
docker run --rm -d -p 8081:8080 registry.redhat.io/offline-knowledge-portal/rhokp-rhel9:latest
```

> **Note:** Remove `-d` to run in the foreground.

* The service listens on **port 8081** on the host (mapped from 8080 in the
  container). Lightspeed Stack itself listens on `8080`, so this avoids port
  conflicts.
* `rag.okp.rhokp_url` is the OKP **base** URL (default
  `http://localhost:8081`). Lightspeed Stack appends `/mcp`. Do not put
  `/solr` or `/mcp` in `rhokp_url`.
* Confirm the portal page:

  ```bash
  curl -s http://localhost:8081
  ```

  Or visit **http://localhost:8081**.
* Confirm MCP `initialize` (this is the path Lightspeed Stack uses):

  ```bash
  curl -sS -X POST http://localhost:8081/mcp \
    -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"lcs","version":"0.0.0"}}}'
  ```

  A successful body includes `protocolVersion`. `initialize` only checks that
  the MCP endpoint accepts a connection. The image sets Apache `Timeout 10`,
  and `/mcp` is proxied with that same limit, so a search that takes longer
  returns HTTP 502. Lightspeed then skips OKP and the answer has no OKP
  chunks. Raise `ProxyTimeout` (the Konflux e2e pod sets it to 120 seconds)
  when searches come back empty.

> **Note:** Override the default URL with `RH_SERVER_OKP` (see Step 2) or with
> `rag.okp.rhokp_url` in `lightspeed-stack.yaml`.

---

## Step 2: Install Dependencies and Set Environment Variables

Install dependencies:

```bash
uv sync --group dev
```

Set required environment variables:

```bash
export OPENAI_API_KEY=<your-openai-api-key>

# OKP base URL (Lightspeed Stack appends /mcp)
# When Lightspeed Stack runs on the host and OKP is in a container:
export RH_SERVER_OKP=http://localhost:8081
# If Lightspeed Stack also runs in a container (Podman):
# export RH_SERVER_OKP=http://host.containers.internal:8081
# Docker:
# export RH_SERVER_OKP=http://host.docker.internal:8081
```

### EnMaaS (OpenAI-compatible remote LLM)

Export the EnMaaS token, gateway URL, and model id. Wire the same values into
`inference` on your Lightspeed YAML:

```bash
export ENMAAS_KEY=<token>
export OPENAI_BASE_URL=https://api.enmaas.devshift.net/v1
export E2E_OPENAI_MODEL=rits/zai-org/glm-5-3
```

```yaml
inference:
  default_provider: openai
  default_model: "rits/zai-org/glm-5-3"
  providers:
    - type: openai
      id: openai
      api_key_env: ENMAAS_KEY
      config:
        base_url: ${env.OPENAI_BASE_URL}
      allowed_models:
        - ${env.E2E_OPENAI_MODEL:=rits/zai-org/glm-5-3}
```

Set **`config.base_url`** to the EnMaaS gateway. Without it, the OpenAI
provider uses the public OpenAI endpoint and rejects the EnMaaS key—even when
OKP search already succeeded.

Restart Lightspeed Stack after changing these fields so the process reloads
YAML.

---

## Step 3: Configure Lightspeed Stack

### Enable OKP in Lightspeed Stack

Edit your Lightspeed Stack config file (for example `lightspeed-stack.yaml`)
and add a top-level `rag` section. OKP is used only when `"okp"` is listed
under inline and/or tool sources.

**Inline RAG:**

```yaml
rag:
  retrieval:
    inline:
      sources:
        - okp
      max_chunks: 3      # Cap after fetch and optional rerank
  okp:
    rhokp_url: ${env.RH_SERVER_OKP:=http://localhost:8081}
    offline: true
    max_chunks: 5        # Rows requested from the MCP search tool (1–20)
```

**Tool RAG:**

```yaml
rag:
  retrieval:
    tool:
      sources:
        - okp
      max_chunks: 10     # Cap on matches returned by search_knowledge
  okp:
    rhokp_url: ${env.RH_SERVER_OKP:=http://localhost:8081}
    offline: true
    max_chunks: 5
```

You can list `"okp"` in both `inline.sources` and `tool.sources`.

* **`rag.retrieval.inline`**: Knowledge searches OKP on every turn and injects
  matches before the model call.
* **`rag.retrieval.tool`**: Knowledge exposes one `search_knowledge` tool. The
  model may or may not call it. Query `tool_calls` still use the public name
  `file_search`.
* **`okp.offline`**: When `true`, `doc_url` joins `okp.rhokp_url` with the
  document `source_path`. When `false`, `doc_url` uses `online_source_url`
  (for example `docs.redhat.com`). See
  [Offline vs online document URLs](#offline-vs-online-document-urls).
* **`max_chunks`**:
  * **`rag.okp.max_chunks`**: rows sent to MCP `search` (accepted range 1–20).
  * **Inline**: `rag.retrieval.inline.max_chunks` is the cap after merge and
    optional rerank.
  * **Tool**: `rag.retrieval.tool.max_chunks` is the cap on matches returned
    by the tool.

Do **not** add OKP under `mcp_servers`. The Knowledge source owns the MCP
session. A second MCP registration would expose an unmoderated search tool.

Changes to `rag.okp` require a Lightspeed Stack restart. The Knowledge source
is built at process start.

### Offline vs online document URLs

`rhokp_url` (from `${env.RH_SERVER_OKP}` or the YAML default) is both the MCP
base URL **and** the host for **offline** citations.

| Deployment | Typical `RH_SERVER_OKP` | MCP endpoint | Offline `doc_url` host |
|------------|-------------------------|--------------|-------------------------|
| Local container OKP | `http://localhost:8081` | `http://localhost:8081/mcp` | `localhost:8081` |
| In-cluster OKP | `http://okp-service-svc:8080` | `http://okp-service-svc:8080/mcp` | `okp-service-svc` |

Online mode (`offline: false`) returns public `online_source_url` values and
does not use `rhokp_url` for the citation host. Offline URLs are for clients
that can reach your OKP mirror; they are not required to be public internet
links.

### Product filters

Restrict which products (and versions) OKP searches. The MCP `search` tool
matches `product` exactly, OR-combines `versions` on one entry, and
OR-combines several entries. An empty `versions` list matches every version
of that product. When `products` is empty, OKP is not restricted by product.

**Static filter in YAML** (every search):

```yaml
okp:
  rhokp_url: ${env.RH_SERVER_OKP:=http://localhost:8081}
  offline: false
  max_chunks: 5
  products:
    - product: openshift_container_platform
      versions:
        - "4.21"
```

**Per-request override** on `/v1/query` (and streaming/responses) via
`okp_products`. When the request includes this field, it replaces the YAML
`products` for that turn:

```bash
curl -sX POST http://localhost:8080/v1/query \
  -H "Content-Type: application/json" \
  -d '{
    "query": "Security best practices",
    "okp_products": [
      {"product": "ansible_automation_platform"},
      {"product": "red_hat_enterprise_linux"}
    ]
  }'
```

There is no Solr `fq` / `chunk_filter_query` and no per-request `solr`
object. Product restrictions are `products` in YAML and `okp_products` on
the request.

---

## Step 4: Launch Lightspeed Stack

Run Lightspeed Stack as a single process on port **8080**. Point it at the
YAML from Step 3 (`rag.okp` plus `inference`).

```bash
export RH_SERVER_OKP=http://localhost:8081
# Plus ENMAAS_KEY / OPENAI_BASE_URL (EnMaaS) or OPENAI_API_KEY from Step 2

uv run python src/lightspeed_stack.py -c lightspeed-stack.yaml
```

Lightspeed Stack has launched successfully when you see this log output:

```log
INFO     uvicorn.error: Application startup complete.
INFO     uvicorn.error: Uvicorn running on http://0.0.0.0:8080 (Press CTRL+C to quit)
```

The Behave suite `okp_rag.feature` (`@cfg_okp`, `@konflux-only`) runs in
Konflux in CI. For local runs, see
[Running OKP RAG tests locally](../testing/e2e_testing.md#running-okp-rag-tests-locally).

---

## Step 5: Verify the Stack

Send a query and check that the response includes OKP chunks:

```bash
curl -sX POST http://localhost:8080/v1/query \
  -H "Content-Type: application/json" \
  -d '{"query": "configure remote desktop using gnome"}' | jq .
```

* Adjust the URL and port if your Lightspeed Stack API is exposed elsewhere.
* In the JSON, look for `rag_chunks` and `referenced_documents` with
  `"source": "okp"`.

Example response excerpt:

```json
"rag_chunks": [
  {
    "content": "You can connect from a Red Hat Enterprise Linux client to a remote desktop server...",
    "source": "okp",
    "score": 0.82,
    "attributes": {
      "knowledge_source": "okp",
      "title": "Administering RHEL by using the GNOME desktop environment",
      "product": "red_hat_enterprise_linux",
      "doc_id": "/documentation/en-us/red_hat_enterprise_linux/10/html-single/administering_rhel_by_using_the_gnome_desktop_environment/index"
    }
  }
],
"referenced_documents": [
  {
    "doc_url": "http://localhost:8081/documentation/en-us/red_hat_enterprise_linux/10/html-single/administering_rhel_by_using_the_gnome_desktop_environment/index",
    "doc_title": "Administering RHEL by using the GNOME desktop environment",
    "source": "okp",
    "document_id": "/documentation/en-us/red_hat_enterprise_linux/10/html-single/administering_rhel_by_using_the_gnome_desktop_environment/index"
  }
]
```

If you see no RAG context, verify:

1. OKP MCP answers `initialize` at `{RH_SERVER_OKP}/mcp` (Step 1).
2. `lightspeed-stack.yaml` lists `okp` under `rag.retrieval.inline.sources`
   and/or `rag.retrieval.tool.sources`.
3. You restarted Lightspeed Stack after changing YAML.

If OKP is listed as a source but the MCP server is unreachable, the query
should still return HTTP 200. OKP contributes no matches (`rag_chunks` and
`referenced_documents` empty for that source). Other Knowledge sources (BYOK)
still run.

To force tool RAG in a manual test, send a system prompt that names
`search_knowledge`. The response `tool_calls[].name` remains `file_search`.
