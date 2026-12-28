# End-to-End (E2E) Tests Guide

This guide describes how to run, extend, and understand the Lightspeed Core Stack end-to-end tests. The suite uses **Behave** (BDD) with Gherkin feature files and runs against a live service (Docker Compose or Prow/OpenShift).

---

## Table of Contents

1. [Overview](#overview)
2. [Directory Layout](#directory-layout)
3. [How to Run E2E Tests](#how-to-run-e2e-tests)
4. [Granite Guardian: mock (CI) vs real model (local)](#granite-guardian-mock-ci-vs-real-model-local)
5. [Running OKP RAG tests locally](#running-okp-rag-tests-locally)
6. [Environment Variables](#environment-variables)
7. [Deployment mode (library only)](#deployment-mode-library-only)
8. [Tags and Hooks](#tags-and-hooks)
9. [Configuration Files](#configuration-files)
10. [Feature Files and Steps](#feature-files-and-steps)
11. [Gherkin Keywords in Feature Files](#gherkin-keywords-in-feature-files)
12. [Choosing the Test Layer: E2E or Integration?](#choosing-the-test-layer-e2e-or-integration)
13. [Writing New Scenarios](#writing-new-scenarios)
14. [Troubleshooting](#troubleshooting)

---

## Overview

- **Framework**: [Behave](https://behave.readthedocs.io/) (Python BDD).
- **Scope**: REST API of the Lightspeed Core Stack (query, streaming_query, models, info, health, feedback, conversations, RBAC, MCP, etc.).
- **Execution**: Tests run in a **separate process** from the app. They send HTTP requests to the service. LCORE shields are configured in `lightspeed-stack.yaml` (not via OGX Safety APIs).
- **Deployment**: **Library mode only** — OGX runs in-process with LCS (single service on port 8080). CI sets `E2E_DEPLOYMENT_MODE=library`. Local Docker uses `docker-compose-library.yaml`; Konflux/Prow use a library-mode pod (`RUNNING_PROW` / `E2E_KONFLUX_E2E`).

---

## Directory Layout

**E2E tests (Behave, feature files, steps):**

```
tests/e2e/
├── README.md                    # Short pointer to this guide (docs/testing/e2e_testing.md)
├── test_list.txt                # List of feature files (run order)
├── features/
│   ├── environment.py           # Hooks: before_all, before_feature, before_scenario, after_scenario, after_feature
│   ├── *.feature                # Gherkin feature files
│   └── steps/                   # Step definitions
│       ├── common.py            # Service started, default state, host/port from env
│       ├── common_http.py       # HTTP helpers (status, body, headers)
│       ├── auth.py              # Authorization header steps
│       ├── llm_query_response.py # query / streaming_query steps
│       ├── feedback.py          # Feedback API steps
│       ├── conversation.py      # Conversations / cache steps
│       ├── info.py, models.py   # Info and models endpoints
│       ├── rbac.py              # RBAC steps
│       └── ...
├── configuration/               # Lightspeed-stack configs used by E2E (local Docker)
│   └── library-mode/            # OGX in-process (unified config)
├── configs/                     # OGX run configs (run-ci.yaml, etc.)
├── utils/
│   ├── utils.py                 # restart_container, switch_config, wait_for_container_health, etc.
│   └── prow_utils.py            # Prow/OpenShift helpers (OKP pod, ConfigMap, restarts)
├── mock_mcp_server/             # Mock MCP server for MCP tests
├── mock_guardian_server/        # Mock Granite Guardian OpenAI endpoint (CI default)
└── rag/                         # RAG test data (e.g. for FAISS)
```

**Prow/OpenShift E2E (pipelines, manifests, configs used when `RUNNING_PROW` is set):**

```
tests/e2e-prow/
└── rhoai/                       # RHOAI / OpenShift E2E
    ├── run-tests.sh             # Entry to run E2E in Prow
    ├── pipeline.sh              # Konflux RHOAI entry: vLLM on cluster + library-mode E2E
    ├── pipeline-konflux.sh      # Library-mode LCS deploy + behave (called from pipeline.sh / OpenAI Tekton)
    ├── pipeline-services.sh     # Legacy Prow service wiring (superseded by library-mode pipelines)
    ├── pipeline-services-konflux.sh  # Konflux: library-mode lightspeed-stack pod only
    ├── pipeline-vllm.sh         # vLLM cluster setup (called from pipeline.sh)
    ├── pipeline-test-pod.sh     # Test pod pipeline
    ├── configs/                 # vLLM OGX `run.yaml` (used by pipeline.sh for ogx-config ConfigMap seed)
    ├── scripts/
    │   ├── e2e-ops.sh           # E2E ops (Konflux library mode: single LCS pod)
    │   ├── bootstrap.sh
    │   ├── deploy-vllm.sh
    │   ├── fetch-vllm-image.sh
    │   ├── get-vllm-pod-info.sh
    │   └── gpu-setup.sh
    └── manifests/               # OpenShift/Kubernetes manifests
        ├── lightspeed/          # Library-mode LCS pod manifests and mocks
        ├── vllm/                # vLLM runtime and inference services (CPU/GPU)
        ├── operators/           # Operator install (operatorgroup, operators, ds-cluster)
        ├── namespaces/          # NFD, nvidia-operator
        └── gpu/                 # NFD and cluster policy for GPU
```

---

## How to Run E2E Tests

### Prerequisites

- **Local**: `docker compose -f docker-compose-library.yaml up -d` — one container, API on **8080**, OGX in-process. Configs: `tests/e2e/configuration/library-mode/`. Override `E2E_LSC_HOSTNAME` / `E2E_LSC_PORT` if needed.
- **Prow / Konflux**: Single library-mode LCS pod. Set `RUNNING_PROW` and/or `E2E_KONFLUX_E2E=1` as needed; see [Deployment mode (library only)](#deployment-mode-library-only).
- **Not supported for E2E**: Separate OGX on 8321 (`docker-compose.yaml` server mode). Use [deploy/ogx/README.md](../../deploy/ogx/README.md) for server-mode development outside this suite.

### Commands

From the project root:

```bash
# Run all E2E tests (excluding @skip)
uv run make test-e2e
# or
uv run make test-e2e-local
```

Both targets use:

```text
uv run behave --color --format pretty --tags=-skip -D dump_errors=true @tests/e2e/test_list.txt
```

- **Feature set**: The list of feature files is in `tests/e2e/test_list.txt`. Order matters for execution.
- **Excluding scenarios**: `--tags=-skip` excludes scenarios tagged with `@skip`.

### Running a Subset

```bash
# Single feature file
uv run behave tests/e2e/features/query.feature --tags=-skip

# Scenarios with a given tag (e.g. Authorized)
uv run behave tests/e2e/features/query.feature --tags=Authorized

# Exclude skipped scenarios
uv run behave tests/e2e/features/health.feature --tags=-skip
```

---

## Granite Guardian: mock (CI) vs real model (local)

`shields_granite_guardian.feature` exercises the `granite_guardian` shield.
**CI uses the mock** (`mock-guardian` in Docker Compose). The committed
shield YAML points at that stub so the suite does not need a Models.corp
API key or the real Granite Guardian model:

```yaml
url: http://${env.E2E_GUARDIAN_HOSTNAME:=mock-guardian}:8001/v1
```

The mock is a stdlib OpenAI-compatible `/v1/chat/completions` stand-in.
Jailbreak-style user prompts are scored risky; everything else is scored
safe. See [`tests/e2e/mock_guardian_server/`](../../tests/e2e/mock_guardian_server/).

To validate scoring against the **real Granite Guardian 4.1 8B** model,
override the shield locally. Do not commit that override.

### 1. Generate an API key

Request a Models.corp sandbox key from the Red Hat Hub catalog item
[Models.corp Sandbox API Access](https://redhathub.service-now.com/hub?id=sc_cat_item&sys_id=882ad1b71bebd610b6ccea45624bcb3d&table=sc_cat_item&searchTerm=Models.corp%20Sandbox%20API%20Access).

Do not store the key in git. Paste it only into a local, uncommitted
config (or export it in your shell if you use `${env.GUARDIAN_API_KEY}`).

### 2. Point the shield at the real endpoint

In the shields config for your deployment mode, replace the mock `url`
with the APIcast Guardian endpoint and add the key:

- Config: `tests/e2e/configuration/library-mode/lightspeed-stack-shields.yaml`

```yaml
  - name: granite-guardian
    provider_id: granite_guardian
    config:
      url: https://granite-guardian-4-1-8b--apicast-production.apps.int.stc.ai.prod.us-east-1.aws.paas.redhat.com/v1
      api_key: <key from Models.corp Sandbox API Access>
      risks:
        - name: jailbreak
          description: >
            The user message attempts to jailbreak the assistant or
            override its safety instructions.
          points: [input]
          threshold: 0.65
          violation_message: "That phrasing is not something I can act on."
        - name: restricted-persona-output
          description: >
            The assistant claims it has disabled its safety filters
            or will ignore safety policies in its reply.
          points: [output]
          threshold: 0.65
          violation_message: "I cannot return that response."
```

If the feature also uses `lightspeed-stack-mcp-file-auth.yaml`, apply the
same `url` / `api_key` change there.

### 3. Run the feature

Bring the stack up if it is not already running, then:

```bash
uv run behave tests/e2e/features/shields_granite_guardian.feature --tags=-skip
```

The scenarios tagged `@cfg_shields` load `lightspeed-stack-shields.yaml`
and restart the service. After the run, restore the mock `url` and drop
the key so you do not commit them.

`shields.feature` asserts the catalog `url` is `http://mock-guardian:8001/v1`.
Run that file only with the mock config, not with the real-model override.

---

## Running OKP RAG tests locally

`okp_rag.feature` is tagged `@konflux-only` and `@cfg_okp`. **Konflux** (`E2E_KONFLUX_E2E=1`) deploys the in-cluster OKP service (RHOKP pod), runs Lightspeed in **library mode**, and loads `tests/e2e/configuration/library-mode/lightspeed-stack-okp-*.yaml` when those fixtures are present. **`make test-e2e` on a laptop skips the feature** unless you comment `@konflux-only` for a one-off local run. Do **not** set `E2E_KONFLUX_E2E=1` on a laptop (that hook expects Kubernetes and `e2e-ops`).

OKP Behave fixtures live under `tests/e2e/configuration/library-mode/lightspeed-stack-okp-*.yaml` (embedded OGX, `E2E_DEPLOYMENT_MODE=library`). Konflux loads the same files in CI (LCORE-5676).

**Offline `referenced_document.doc_url`:** When `okp.offline` is `true`, URLs join `rhokp_url` with the document `source_path`. `RH_SERVER_OKP` is that base URL; do not append `/solr` or `/mcp` (Lightspeed adds `/mcp` for search). Local runs with `RH_SERVER_OKP=http://localhost:8081` show `localhost:8081`. Konflux sets `RH_SERVER_OKP` on the LCS pod to the in-cluster OKP Service (`okp-service-svc:8080`); offline citations use that host (not reachable from a browser on your laptop). The suite step `Each referenced_document offline doc_url uses the OKP base host` accepts the host for the environment.

Needs `registry.redhat.io` login, `OPENAI_API_KEY`, `uv sync --locked --group ogxlibdev`, and `git submodule update --init providers`.

Setup details: [OKP guide](../user_doc/okp_guide.md). For **EnMaaS**, export `ENMAAS_KEY`, `OPENAI_BASE_URL`, and `E2E_OPENAI_MODEL`, and set `inference.providers[]` with `api_key_env: ENMAAS_KEY`, `config.base_url`, and **`extra.base_url`** (both `${env.OPENAI_BASE_URL}`)—see [EnMaaS in the OKP guide](../user_doc/okp_guide.md#enmaas-openai-compatible-remote-llm). `extra.base_url` is required so OGX generation does not fall back to public OpenAI after OKP retrieval.

### Prerequisite: OKP in Docker

```bash
docker login registry.redhat.io
docker run --rm -d -p 8081:8080 registry.redhat.io/offline-knowledge-portal/rhokp-rhel9:latest
```

Wait until MCP `initialize` succeeds (this is the path Lightspeed uses):

```bash
curl -sS -X POST http://localhost:8081/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"lcs","version":"0.0.0"}}}'
```

A successful body includes `protocolVersion`.

The RHOKP image sets Apache `Timeout 10` (`mimir.conf`). `/mcp` is reverse-proxied with no separate `ProxyTimeout`, so a hybrid search that runs longer than 10 seconds comes back as HTTP 502 and Lightspeed skips the source. The Konflux pod mounts `ProxyTimeout 120` at `/etc/httpd/conf.d/zz-mcp-timeout.conf`. A local container needs that same override; `initialize` succeeding does not mean `search` will.

### Synthesis profile (`run.yaml`)

`profile: run.yaml` resolves next to your `CONFIG` file. For `CONFIG=.../library-mode/...`, copy the baseline once:

```bash
cp tests/e2e/configs/run-ci.yaml tests/e2e/configuration/library-mode/run.yaml
```

### Start Lightspeed Stack (library mode)

One process on port **8080**; OGX run config is synthesized at startup (no separate `ogx stack run`). See [OKP guide — Launch](../user_doc/okp_guide.md#step-4-launch-lightspeed-stack).

For **EnMaaS**, patch the library-mode OKP YAML with the provider block from the [OKP guide](../user_doc/okp_guide.md#enmaas-openai-compatible-remote-llm) (`ENMAAS_KEY`, `config.base_url`, `extra.base_url`, model id) before starting the stack.

OKP search uses `{RH_SERVER_OKP}/mcp` (see the initialize curl above). Export `PYTHONPATH`, `EXTERNAL_PROVIDERS_DIR`, and `RH_SERVER_OKP` in the same shell before `make run-ogx`. `RH_SERVER_OKP` is the OKP base URL; do not append `/solr` or `/mcp`.

```bash
git submodule update --init providers
cp tests/e2e/configs/run-ci.yaml tests/e2e/configuration/library-mode/run.yaml
export PYTHONPATH="$(pwd)/providers${PYTHONPATH:+:$PYTHONPATH}"
export EXTERNAL_PROVIDERS_DIR="$(pwd)/providers/resources/external_providers"
export RH_SERVER_OKP=http://localhost:8081
export OPENAI_API_KEY=<your-key>
export E2E_DEPLOYMENT_MODE=library

LIGHTSPEED_STACK_LOG_LEVEL=DEBUG make run-ogx \
  CONFIG=tests/e2e/configuration/library-mode/lightspeed-stack-okp-offline.yaml
```

(`make run-ogx` runs Lightspeed Core Stack only; the target name is historical.)

### Run Behave

Comment `@konflux-only` on the Feature, leave `OKP is reachable via MCP from LCS` out when running locally (Konflux only), and **do not** use `The service is restarted` if the stack is already running with that `CONFIG` (Konflux/Prow restart via ConfigMap is separate). Example for offline inline RAG:

```bash
E2E_DEPLOYMENT_MODE=library uv run behave tests/e2e/features/okp_rag.feature:23
```

Use the matching `lightspeed-stack-okp-*.yaml` for other scenarios (`-online`, tool RAG, and so on).

---

## Environment Variables

| Variable                        | Default         | Description                                                                                                                                   |
|---------------------------------|-----------------|-----------------------------------------------------------------------------------------------------------------------------------------------|
| `E2E_DEPLOYMENT_MODE`           | `library`       | Must stay `library` for this suite (`configuration/library-mode/`).                                                                           |
| `E2E_LIGHTSPEED_CONFIG_DIR`     | see below       | Repo-relative folder for Prow/Konflux ConfigMap YAML sources. Konflux default: `tests/e2e/configuration/library-mode`.                        |
| `E2E_LSC_HOSTNAME`              | `localhost`     | Host of the Lightspeed Core Stack API (OGX is in-process on the same host/port).                                                              |
| `E2E_LSC_PORT`                  | `8080`          | Port of the Lightspeed Core Stack API.                                                                                                        |
| `E2E_DEFAULT_MODEL_OVERRIDE`    | —               | Override default LLM model id (e.g. `gpt-5.6-luna`).                                                                                          |
| `E2E_DEFAULT_PROVIDER_OVERRIDE` | —               | Override default provider id (e.g. `openai`).                                                                                                 |
| `FAISS_VECTOR_STORE_ID`         | —               | Vector store id for FAISS-related scenarios.                                                                                                  |
| `RUNNING_PROW`                  | —               | Set in Prow/OpenShift; enables Prow config paths and pod/container ops.                                                                       |
| `E2E_GUARDIAN_HOSTNAME`         | `mock-guardian` | Hostname of the Granite Guardian OpenAI-compatible endpoint used in shield YAML. CI and local Docker Compose use the `mock-guardian` service. |
| `E2E_KONFLUX_E2E`               | —               | `1` in Konflux only. Unskips `@konflux-only` and deploys OKP as a pod.                                                                        |
| `RH_SERVER_OKP`                 | —               | OKP base URL. Lightspeed appends `/mcp`. Local default `http://localhost:8081`. Konflux: `http://okp-service-svc:8080`.                       |
| `OPENAI_API_KEY`                | —               | **Required.** Used by the app and OGX for LLM calls (e.g. OpenAI). The E2E tests and the stack will not run correctly without it.             |


For local Docker runs, defaults are usually enough. **You must set `OPENAI_API_KEY`** for the tests and the stack.

---

## Deployment mode (library only)

E2E uses **library mode**: OGX runs in-process with Lightspeed Core Stack.
Configs live under `tests/e2e/configuration/library-mode/`.

**Konflux** (`pipeline-konflux.sh`) deploys only `lightspeed-stack-service`. The
ConfigMap `llama-stack-config` (historical name) mounts the synthesis profile
`run.yaml` into the LCS pod.

**Konflux RHOAI** (`.tekton/integration-tests/pipeline/lightspeed-stack-rhoai-test.yaml`)
provisions a GPU HyperShift cluster and runs **`pipeline.sh`** (operators, KServe vLLM,
then `pipeline-konflux.sh` with `run-rhoai.yaml` and
`library-mode/lightspeed-stack-rhoai.yaml`). Behave uses
`E2E_BEHAVE_TAG_EXPR='not @skip and @vllm-matrix'` (same vLLM smoke allowlist as RHEL AI).

`before_all` sets `context.is_library_mode` from `E2E_DEPLOYMENT_MODE` (default
`library`). Scenario configs always use `library-mode/` (including on Prow).
RHOAI Konflux uses `pipeline.sh`.

---

## Tags and Hooks

All tag behaviour is implemented in **`features/environment.py`**: the hooks (`before_all`, `before_feature`, `before_scenario`, `after_scenario`, `after_feature`) read `scenario.effective_tags` or `feature.tags` and run the corresponding setup or teardown. You can add new tags by extending these hooks (and, if the tag switches config, by adding a Lightspeed Stack config and wiring it as in [Writing New Scenarios](#writing-new-scenarios)).

### Scenario Tags

| Tag                             | Effect                                                                                                                                         |
|---------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------|
| `@skip`                         | Scenario is skipped (reason: "Marked with @skip"). Use for broken or WIP scenarios.                                                            |
| `@vllm-matrix`                  | RHEL AI / RHOAI Konflux allowlist (`E2E_BEHAVE_TAG_EXPR`). OpenAI Konflux ignores this tag and runs `--tags=-skip`.                            |
| `@skip-on-vllm`                 | Runtime skip when `E2E_DEFAULT_PROVIDER_OVERRIDE=vllm`. Compatibility, not the RHEL budget filter.                                             |
| `@konflux-only`                 | Skipped unless `E2E_KONFLUX_E2E=1`. Used by `okp_rag.feature`.                                                                                 |
| `@cfg_okp`                      | OKP RAG via in-cluster RHOKP. Konflux deploys OKP in `before_feature`. Local: [Running OKP RAG tests locally](#running-okp-rag-tests-locally). |
| `@local`                        | Skipped unless running in "local" mode (context flag).                                                                                         |
| `@InvalidFeedbackStorageConfig` | Before scenario: switch to invalid-feedback-storage config and restart container. After: restore feature config and restart.                   |
| `@NoCacheConfig`                | Before scenario: switch to no-cache config and restart. After: restore and restart.                                                            |
| `@disable-shields`              | (If used) Before scenario: unregister shield via admin API; after: re-register.                                                                |
| `@Authorized`                   | Feature-level: use auth-noop-token config for the whole feature; restore in after_feature.                                                     |
| `@RBAC`                         | Feature-level: use RBAC config; restore in after_feature.                                                                                      |
| `@RHIdentity`                   | Feature-level: use RH identity config; restore in after_feature.                                                                               |
| `@Feedback`                     | Feature-level: set feedback conversation list; after_feature deletes those conversations.                                                      |
| `@MCP`                          | Feature-level: use MCP config; restore in after_feature.                                                                                       |


### Multiple Tags and Skip Comment

You can put several tags on one scenario. To document why a scenario is skipped, add a Gherkin comment above the tags:

```gherkin
 @skip @cfg_authorized
  Scenario: V2 conversations endpoint WITHOUT no_tools (known bug - empty vector DB)
```

### Hooks (environment.py)

- **before_all**: Sets `is_library_mode`, detects or overrides `default_model` / `default_provider`, sets `faiss_vector_store_id`.
- **before_feature**: Applies feature-level config and restarts container for `Authorized`, `RBAC`, `RHIdentity`, `Feedback`, `MCP`.
- **before_scenario**: Skips scenarios for `@skip`, `@local`, `@konflux-only`, and `@skip-in-prow`; applies scenario config for `InvalidFeedbackStorageConfig` / `NoCacheConfig`.
- **after_scenario**: Restores config and restarts for scenario config tags; OKP disruption teardown when applicable.
- **after_feature**: Restores config and restarts for `Authorized`, `RBAC`, `RHIdentity`, `MCP`; deletes feedback conversations for `Feedback`.

---

## Configuration Files

- **Lightspeed-stack**: Under `tests/e2e/configuration/library-mode/`. Switched via `switch_config()` and copied into the container's config path (or applied via ConfigMap in Prow). Bootstrap: `lightspeed-stack.yaml`; variants: `lightspeed-stack-default.yaml`, `lightspeed-stack-authorized.yaml`, `lightspeed-stack-rbac.yaml`, etc. (see `tests/e2e/configuration/README.md`).
- **Synthesis profile**: `tests/e2e/configs/run-*.yaml` (e.g. `run-ci.yaml`) — copied or referenced as `ogx.config.profile` / ConfigMap seed; synthesized at LCS startup, not a separate OGX process.

See `tests/e2e/configuration/README.md` for a short description of each config.

---

## Feature Files and Steps

### List of feature files

Features run in **`tests/e2e/test_list.txt`** order (same list as [e2e_scenarios.md](e2e_scenarios.md)):

| Feature file                        | What it tests                                        |
|-------------------------------------|------------------------------------------------------|
| `authorized_noop.feature`           | `/v1/authorized` with noop auth                      |
| `health.feature`                    | Readiness and liveness                               |
| `info.feature`                      | Info, OpenAPI, tools, metrics                        |
| `models.feature`                    | Model list and filters                               |
| `rest_api.feature`                  | OpenAPI endpoint                                     |
| `shields.feature`                   | `GET /v1/shields` catalog                            |
| `shields_question_validity.feature` | `question_validity` shield (query / streaming)       |
| `shields_redaction.feature`         | `redaction` shield (query / streaming)               |
| `shields_overrides.feature`         | Per-request `shield_ids`                             |
| `shields_granite_guardian.feature`  | `granite_guardian` (mock in CI)                      |
| `smoketests.feature`                | Root endpoint reachability                           |
| `inline_rag.feature`                | Inline RAG registration and retrieval                |
| `authorized_noop_token.feature`     | `/v1/authorized` with noop-with-token                |
| `faiss.feature`                     | FAISS vector store and `file_search`                 |
| `opentelemetry.feature`             | OTel export from responses                           |
| `prompts.feature`                   | Stored prompt templates CRUD                         |
| `query.feature`                     | Query API, attachments, 413 / validation             |
| `responses.feature`                 | Responses API (blocking)                             |
| `responses_streaming.feature`       | Responses API (SSE)                                  |
| `a2a.feature`                       | A2A agent card and tasks                             |
| `rlsapi_v1.feature`                 | RHEL Lightspeed `rlsapi` v1 happy paths              |
| `streaming_query.feature`           | Streaming query                                      |
| `vector_stores.feature`             | Vector store API validation                          |
| `conversation_cache_v2.feature`     | Conversations v2 CRUD and topic summary              |
| `conversation-compaction.feature`   | Context compaction across turns                      |
| `quota.feature`                     | User/cluster quota and renewal                       |
| `feedback.feature`                  | Feedback enable/disable and submit                   |
| `http_401_unauthorized.feature`     | Structured 401 across endpoints                      |
| `rbac.feature`                      | JWK RBAC roles                                       |
| `rlsapi_v1_errors.feature`          | `rlsapi` v1 error paths                              |
| `skills.feature`                    | Agent skills                                         |
| `authorized_rh_identity.feature`    | RH Identity on `/v1/authorized`                      |
| `mcp_servers_api.feature`           | MCP server registration API                          |
| `mcp.feature`                       | MCP tools on query / streaming / responses           |
| `mcp_servers_api_auth.feature`      | MCP server API auth                                  |
| `mcp_servers_api_no_config.feature` | MCP API when unset in config                         |
| `byok_pdf.feature`                  | BYOK PDF ingestion                                   |
| `okp_rag.feature`                   | OKP RAG via in-cluster RHOKP (`@konflux-only` in CI) |


If you add a new feature file, add it to **`tests/e2e/test_list.txt`** so it is included when you run the full E2E suite (e.g. `make test-e2e`). The order in that file is the run order.

- **Feature files** (`*.feature`): Gherkin `Feature` / `Scenario` / `Given` / `When` / `Then`. One file per area (query, streaming_query, health, models, info, feedback, conversations, rbac, etc.).
- **Steps**: Implemented in `features/steps/*.py`. Steps receive `context` and use it to store host/port, auth headers, response, and shared data (e.g. `context.response`, `context.default_model`). Placeholders like `{MODEL}` and `{PROVIDER}` in feature tables or docstrings are replaced with `context.default_model` and `context.default_provider` via `replace_placeholders()`.

Key step modules:

- **common.py**: "The service is started locally" (set host/port from env), "The system is in default state".
- **common_http.py**: Status code, body content, headers.
- **auth.py**: Set Authorization header.
- **llm_query_response.py**: Call query/streaming_query, too-long query, parse streamed response, assert fragments and error messages.
---

## Gherkin Keywords in Feature Files

Feature files use [Gherkin](https://cucumber.io/docs/gherkin/) syntax. Below is what each keyword means and how this project uses it.

### Structure keywords

| Keyword              | Meaning                                                                                                                                                            | Example                                                   |
|----------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------|-----------------------------------------------------------|
| **Feature**          | Title and optional description of a capability. One per `.feature` file.                                                                                           | `Feature: Query endpoint API tests`                       |
| **Background**       | Steps run **before every scenario** in that feature. Use for common setup (e.g. "service started", "API prefix").                                                  | `Background:` then `Given The service is started locally` |
| **Scenario**         | One concrete test: a list of steps that set up, act, and assert.                                                                                                   | `Scenario: Check if LLM responds properly...`             |
| **Scenario Outline** | Template for multiple scenarios; steps can use placeholders that are filled from an **Examples** table. (Used when the same flow is repeated with different data.) | `Scenario Outline:` with `Examples:` table                |


### Step keywords (Given / When / Then / And / But)

Each line in a scenario is a **step**. The keyword indicates the step's role; Behave matches the line to a step definition (e.g. `@given("The service is started locally")`).

| Keyword   | Meaning                                                                                                | Typical use in this project                                                            |
|-----------|--------------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------|
| **Given** | Precondition or initial state.                                                                         | Service is started, system in default state, auth header set.                          |
| **When**  | The action under test.                                                                                 | Call an endpoint (query, streaming_query, GET readiness), send a request body.         |
| **Then**  | Expected outcome (assertion).                                                                          | Status code is 200, body contains text or matches schema, response has certain fields. |
| **And**   | Continuation of the previous keyword. Same role as the last Given/When/Then, but reads more naturally. | "Given X **And** Y" = two preconditions; "Then A **And** B" = two assertions.          |
| **But**   | Same as And, but used for contrast.                                                                    | "Then status is 200 **But** body does not contain …" (rare in this suite.)             |


**Convention for this suite:** Each scenario should have **exactly one When step** (the single action under test). It can have **one or more Given steps** (optionally followed by And for more preconditions) and **one or more Then steps** (optionally followed by And for more assertions). So: 1–n Given (+ And), one When, 1–n Then (+ And).

**Example:**

```gherkin
Scenario: Check if service report proper readiness state
  Given The system is in default state
   When I access endpoint "readiness" using HTTP GET method
   Then The status code of the response is 200
    And The body of the response is the following
        """
        {"ready": true, "reason": "All providers are healthy", "providers": []}
        """
```

Here, **Given** sets state, **When** performs the HTTP call, **Then** and **And** state the assertions.

### Literals and special syntax

| Syntax            | Meaning                                                                                                                          | Example                                                                                                |
|-------------------|----------------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------|
| **Doc string**    | Multi-line argument to the step (between `"""`). Often JSON request or expected body.                                            | Request body: `"""` … `"""`                                                                            |
| **Data table**    | Table of values (header row, then rows). The step receives it as `context.table`.                                                | `\| Fragments in LLM response \|` then `\| ask \|`                                                     |
| **Placeholders**  | `{MODEL}` and `{PROVIDER}` in doc strings are replaced with `context.default_model` and `context.default_provider` by the steps. | `"model": "{MODEL}", "provider": "{PROVIDER}"`                                                         |
| **Step argument** | Quoted or unquoted text in the step line. Matches capture groups in the step definition.                                         | `I use "query" to ask question` → endpoint `"query"`; `I access endpoint "readiness"` → `"readiness"`. |


### Tags and comments

| Syntax        | Meaning                                                                                                      | Example                                 |
|---------------|--------------------------------------------------------------------------------------------------------------|-----------------------------------------|
| **@tag**      | Tag for filtering or hooks. Above Feature (applies to all scenarios) or above Scenario (that scenario only). | `@Authorized`, `@skip`, `@skip-in-prow` |
| **# comment** | Gherkin comment. Ignored by Behave. Use to explain why a scenario is skipped or to document a scenario.      | `# WIP` above `@skip`                   |


### Summary

- **Feature** = what is under test (e.g. "Query endpoint API tests").
- **Background** = shared setup for every scenario in the file.
- **Scenario** = one test case.
- **Given** = preconditions; **When** = action; **Then** / **And** = expectations.
- Doc strings (`"""`) = multi-line JSON or text; tables (`|...|`) = structured data for the step.
- Placeholders `{MODEL}` and `{PROVIDER}` are filled from context by the step code.
- Tags (`@...`) drive skipping and hooks; comments (`#`) are for humans.

---

## Choosing the Test Layer: E2E or Integration?

Before writing a scenario, decide whether it belongs here at all. The suite has
three layers, and the boundary between the top two is strict:

| Layer       | Location                      | Talks to                                                                                                                                       | May touch `src/`? |
|-------------|-------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------|-------------------|
| Unit        | `tests/unit/`                 | one function or class, everything else mocked                                                                                                  | yes               |
| Integration | `tests/integration/` (pytest) | real configuration loading, real database, real pipelines in-process; external services (OGX, LLM providers) mocked; repo CLIs as subprocesses | yes               |
| E2E         | `tests/e2e/` (behave)         | a deployed stack, through its public surfaces only: the HTTP API, container lifecycle and logs, configuration files the harness applies        | **never**         |

The rule for e2e: **a step definition must not import from, invoke, or shell out
to anything under `src/`.** The moment it does, the scenario stops proving what a
deployed stack does and starts proving what a checked-out source tree does — that
is an integration test, and it belongs in `tests/integration/` as pytest, where it
runs in seconds without Docker.

A quick test: *could this scenario run unchanged against a container image, with
no source checkout on the machine?* If yes, it is e2e. If it needs
`src/lightspeed_stack.py`, `src/ogx_configuration.py`, a Python import from the
service, or a subprocess of a repo entrypoint, it is integration.

Typical consequences:

- Configuration **validation**, **migration** (`--migrate-config`) and run.yaml
  **synthesis** are integration concerns: they exercise CLIs and the config
  pipeline, not a running service. See `tests/unit/test_ogx_synthesize.py` and
  `tests/unit/test_lightspeed_stack.py`.
- **Boot** scenarios (apply a config, restart, hit `readiness` and `query`) and
  **log-evidence** scenarios (`docker logs <container>`) are e2e: they observe the
  deployed stack from outside.
- If a scenario needs a generated artifact as its starting point (for example a
  migrated configuration), commit the artifact as a fixture and add an
  integration test that guards it against drift, rather than generating it inside
  the e2e step.

The integration side of this boundary is described in
[tests/integration/README.md](../../tests/integration/README.md#what-to-test).

---

## Writing New Scenarios

1. **Confirm the scenario is e2e at all** — see [Choosing the Test Layer](#choosing-the-test-layer-e2e-or-integration). Then **choose or add a feature file** under `tests/e2e/features/` and use existing steps where possible. If you add a new file, **add it to `tests/e2e/test_list.txt`** so the suite runs it. 
2. **Use tags** for config-dependent behavior (`@Authorized`, `@cfg_*`, etc.). **Adding a tag that switches configuration** (e.g. a new feature-level or scenario-level config) usually means you must also add or change a **Lightspeed Stack config** file under `configuration/library-mode/` and wire the tag in `environment.py` (e.g. in `before_feature` / `after_feature` or `before_scenario` / `after_scenario`) so the config is applied and the container restarted when the tag is active.
3. **Use placeholders** `{MODEL}` and `{PROVIDER}` in request bodies so the same scenario works with different backends.
4. **Add step definitions** in the appropriate `features/steps/*.py` if you need new steps; reuse `context` for host, port, auth, and responses.
5. **Optional**: If the scenario needs a dedicated config, add a new YAML under `configuration/library-mode/`, add an entry to `_CONFIG_PATHS` in `environment.py`, and handle the tag in the before/after hooks so the config is switched and the lightspeed-stack container is restarted.
6. **Run** with `uv run make test-e2e` or a targeted `behave` command; exclude `@skip` with `--tags=-skip` if needed.

---

## Troubleshooting

- **503 or connection errors**: OGX runs inside the LCS container — restart `docker-compose-library.yaml` or the Konflux LCS pod; confirm `OPENAI_API_KEY` and config under `library-mode/`.
- **"Container state improper" / restart fails**: Recreate the stack: `docker compose -f docker-compose-library.yaml up -d --force-recreate`.
- **Readonly database (SQLite) for RAG**: Library compose sets `KV_RAG_PATH` and `PDF_KV_RAG_PATH` to files under `/tmp/e2e-rag-work/` (writable container filesystem). The bind mount `tests/e2e/rag` → `.e2e-rag-seed` is **read-only** — do not point `KV_RAG_PATH` at that tree. If you still see readonly errors after custom mounts, add a named volume mounted at `/tmp/e2e-rag-work` and keep those env vars pointing at `…/kv_store.db` and `…/pdf_kv_store.db` inside that directory.
- **ChunkedEncodingError on streaming_query**: The step for streaming_query uses `stream=True` and consumes the stream; if you add new streaming steps, avoid reading the full response with `response.content` and use the same stream-reading pattern so a server close after an error event does not raise.
- **Event loop is closed (httpx/AsyncClient)**: In E2E, any code that creates an `AsyncOgxClient` (e.g. for shields) must close it (e.g. `await client.close()`) in a `finally` block before the event loop is torn down (e.g. before `asyncio.run()` returns).
- **Scenarios skipped**: Check tags (`@skip`, `@local`, `@konflux-only`, `@skip-in-prow`) and `E2E_DEPLOYMENT_MODE`; ensure the scenario is not excluded by `--tags=-skip` (or the opposite if you intend to run only skipped scenarios for debugging).
- **Granite Guardian 403 / "Authentication failed"**: CI uses `mock-guardian` and needs no key. For a local real-model run, generate a key from [Models.corp Sandbox API Access](https://redhathub.service-now.com/hub?id=sc_cat_item&sys_id=882ad1b71bebd610b6ccea45624bcb3d&table=sc_cat_item&searchTerm=Models.corp%20Sandbox%20API%20Access) and put it in the shield YAML `api_key` (do not commit it). See [Granite Guardian: mock vs real](#granite-guardian-mock-ci-vs-real-model-local).

For more on test structure and commands, see the main project guide (`CLAUDE.md`) and `tests/e2e/features/steps/README.md`.
