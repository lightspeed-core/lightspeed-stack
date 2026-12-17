# AG-UI Widget System Guide

This guide explains how to use the AG-UI widget system in Lightspeed Core
Stack (LCS). LCS exposes an endpoint that speaks the
[AG-UI (Agent-User Interaction) protocol](https://docs.ag-ui.com/introduction),
so a frontend can show agent tool calls as interactive widgets such as
cards, lists, and forms.

The guide has sections for three audiences:

- **Operators** who deploy and configure LCS:
  [Configuration](#configuration-for-operators)
- **Frontend developers** who connect a UI to LCS:
  [API reference](#api-reference-v1agui) and
  [Client integration](#client-integration)
- **MCP server authors** who write the tools that drive widgets:
  [MCP tool authoring](#authoring-mcp-tools-for-ui-widgets)

[Troubleshooting](#troubleshooting) and
[Limitations](#limitations) apply to everyone.

<!-- vim-markdown-toc GFM -->

* [How it works](#how-it-works)
    * [Two kinds of tools](#two-kinds-of-tools)
* [Configuration for operators](#configuration-for-operators)
    * [Authorize the endpoint](#authorize-the-endpoint)
    * [Register MCP servers that provide UI tools](#register-mcp-servers-that-provide-ui-tools)
    * [Enable server mode (optional)](#enable-server-mode-optional)
    * [Allow browser access (CORS)](#allow-browser-access-cors)
    * [Lock down per-request overrides](#lock-down-per-request-overrides)
    * [Complete example](#complete-example)
* [API reference: `/v1/agui`](#api-reference-v1agui)
    * [Request headers](#request-headers)
    * [Request body: `RunAgentInput`](#request-body-runagentinput)
    * [Lightspeed options: `forwardedProps`](#lightspeed-options-forwardedprops)
    * [Response: AG-UI event stream](#response-ag-ui-event-stream)
    * [HTTP errors](#http-errors)
    * [Conversation modes](#conversation-modes)
    * [Sample requests](#sample-requests)
* [Client integration](#client-integration)
    * [`@ag-ui/client`](#ag-uiclient)
    * [CopilotKit](#copilotkit)
    * [Writing your own client](#writing-your-own-client)
* [Authoring MCP tools for UI widgets](#authoring-mcp-tools-for-ui-widgets)
    * [Pattern: input form](#pattern-input-form)
    * [Pattern: A2UI surface (server-defined UI)](#pattern-a2ui-surface-server-defined-ui)
    * [Choosing between an MCP tool and a frontend tool](#choosing-between-an-mcp-tool-and-a-frontend-tool)
* [Troubleshooting](#troubleshooting)
* [Limitations](#limitations)
* [References](#references)

<!-- vim-markdown-toc -->

## How it works

```text
┌────────────────────────┐  POST /v1/agui (RunAgentInput)   ┌──────────────────────────────┐
│  Frontend              │ ───────────────────────────────▶ │  Lightspeed Core Stack       │
│  (CopilotKit, custom)  │                                  │                              │
│                        │ ◀─────────────────────────────── │  auth, RBAC, quota, shields  │
│  Widget renderer:      │  SSE stream of AG-UI events      │  RAG, compaction, telemetry  │
│  maps tool names to    │  RUN_STARTED                     │          │                   │
│  components            │  TEXT_MESSAGE_*                  │          ▼                   │
│                        │  TOOL_CALL_START/ARGS/END        │  pydantic-ai agent ──▶ LLM   │
│  Frontend tools run    │  TOOL_CALL_RESULT                │          │                   │
│  in the browser        │  RUN_FINISHED / RUN_ERROR        │          ▼                   │
└────────────────────────┘                                  │  MCP servers (UI tools)      │
                                                            └──────────────────────────────┘
```

1. The frontend sends an AG-UI `RunAgentInput` to `POST /v1/agui`.
2. LCS authenticates the caller, checks authorization, quota, and
   per-request overrides, and builds an agent with the configured MCP
   servers, shields, RAG sources, and skills.
3. LCS streams the run back as AG-UI events over Server-Sent Events (SSE).
4. The frontend picks a widget for each tool call by looking at the tool
   name, then fills it in from the tool arguments and the tool result.

LCS does not ship any widgets. It delivers tool calls and their results in
a standard format. The frontend decides how each tool is drawn.

### Two kinds of tools

| | MCP tools | Frontend tools |
|---|---|---|
| Defined in | An MCP server listed in `mcp_servers` | The `tools` array of each `RunAgentInput` |
| Runs on | The MCP server, called by LCS | The browser, called by the frontend |
| Name the frontend sees | `mcp__<server name>__<tool name>` | The name the frontend sent |
| Events | `TOOL_CALL_START`, `TOOL_CALL_ARGS`, `TOOL_CALL_END`, then `TOOL_CALL_RESULT` | `TOOL_CALL_START`, `TOOL_CALL_ARGS`, `TOOL_CALL_END`, then the run ends |
| Good for | Fetching data and doing work on the server, then showing the result | Asking the user something: forms, choices |

When the agent calls a frontend tool, the run stops after
`TOOL_CALL_END`. The frontend runs the tool (for example, shows a dialog),
then starts a new run that includes the result as a `tool` message. See
[Returning a frontend tool result](#returning-a-frontend-tool-result-client-mode).

## Configuration for operators

The `/v1/agui` endpoint is always registered. No feature flag turns it on.
What it can do depends on the settings below, all in
`lightspeed-stack.yaml`.

### Authorize the endpoint

The endpoint is protected by the `agui` action. If you configure
`authorization.access_rules`, give `agui` to the roles that should use it:

```yaml
authorization:
  access_rules:
    - role: "*"
      actions: ["agui", "info"]
    # Needed only if clients send forwardedProps.provider / forwardedProps.model
    - role: "power-user"
      actions: ["model_override"]
    # Needed only in server mode, to continue another user's thread
    - role: "support"
      actions: ["read_other_conversations"]
```

See [Authorization](../auth/authorization.md) for how roles are assigned by
each authentication module.

### Register MCP servers that provide UI tools

Widget tools come from MCP servers. Only servers listed under
`mcp_servers` are given to the agent:

```yaml
mcp_servers:
  # A widget server that needs no credentials
  - name: "widgets"
    url: "http://widgets-mcp:8000/mcp"

  # A server that gets the caller's own token
  - name: "cluster"
    url: "http://cluster-mcp:8000/mcp"
    authorization_headers:
      Authorization: "client"   # value comes from the MCP-HEADERS request header

  # A server that gets a shared secret read from a file
  - name: "inventory"
    url: "http://inventory-mcp:8000/mcp"
    authorization_headers:
      X-API-Key: "/var/secrets/inventory-api-key"
    headers:
      - x-rh-identity            # copied from the incoming request
```

The server `name` becomes part of every tool name the frontend sees. A
tool called `show_table` on the `widgets` server reaches the frontend as
`mcp__widgets__show_table`. **Do not rename a server once frontends depend
on it**, because that changes every tool name.

For the `authorization_headers` options (`client`, `kubernetes`, `oauth`,
or a file path), see the
[MCP server configuration](config.md#modelcontextprotocolserver) reference.

> **Note:** `require_approval` on an MCP server is not applied by
> `/v1/agui`.

### Enable server mode (optional)

By default the endpoint runs in **client mode**: the frontend keeps the chat
history and sends all of it with every request. Nothing needs to be
configured for client mode.

**Server mode** lets LCS keep the history. The frontend then sends only the
new messages. Server mode needs agent step persistence, and it also writes
to the LCS database so the thread shows up in the `/v3/conversations` API:

```yaml
# Required for server mode. Without it, server mode requests fail with HTTP 422.
agent_step_persistence:
  type: sqlite
  sqlite:
    db_path: /var/lib/lightspeed/agent-steps.db

# Conversation and turn records. Use a persistent path or PostgreSQL in production.
database:
  sqlite:
    db_path: /var/lib/lightspeed/lightspeed.db

# Optional: summarize long server-mode threads before they overflow the context window
compaction:
  enabled: true
```

Compaction only affects server mode. In client mode the frontend owns the
history and must keep it short enough for the model.

### Allow browser access (CORS)

If the browser calls LCS directly (not through a backend such as the
CopilotKit runtime), allow the frontend's origin. `allow_methods` and
`allow_headers` default to `["*"]`. The example below narrows them to what
`/v1/agui` needs:

```yaml
service:
  cors:
    allow_origins: ["https://console.example.com"]
    allow_methods: ["POST", "OPTIONS"]
    allow_headers: ["Authorization", "Content-Type", "Accept", "MCP-HEADERS"]
```

### Lock down per-request overrides

Clients can change some agent settings through `forwardedProps`. These
settings let you limit that:

| Client option | How to limit it |
|---|---|
| `provider`, `model` | Granted only to roles with the `model_override` action |
| `systemPrompt` | `customization.disable_query_system_prompt: true` rejects it with HTTP 422 |
| `shieldIds` | `customization.disable_shield_ids_override: true` rejects it with HTTP 422 |

### Complete example

```yaml
name: Lightspeed Core Service (LCS)
service:
  host: 0.0.0.0
  port: 8080
  auth_enabled: true
  cors:
    allow_origins: ["https://console.example.com"]
    allow_headers: ["Authorization", "Content-Type", "Accept", "MCP-HEADERS"]

user_data_collection:
  feedback_enabled: false
  transcripts_enabled: false

authentication:
  module: jwk-token
  jwk_config:
    url: https://sso.example.com/realms/demo/protocol/openid-connect/certs
    jwt_configuration:
      role_rules:
        - jsonpath: "$.realm_access.roles[*]"
          operator: contains
          value: lightspeed-user
          roles: ["user"]

authorization:
  access_rules:
    - role: "user"
      actions: ["agui", "list_conversations", "get_conversation", "info"]

inference:
  default_provider: openai
  default_model: gpt-4o-mini

mcp_servers:
  - name: "widgets"
    url: "http://widgets-mcp:8000/mcp"

customization:
  disable_query_system_prompt: true

agent_step_persistence:
  type: sqlite
  sqlite:
    db_path: /var/lib/lightspeed/agent-steps.db

database:
  sqlite:
    db_path: /var/lib/lightspeed/lightspeed.db
```

Inference provider settings are left out above.
Configure them as described in the [Deployment guide](deployment_guide.md).

## API reference: `/v1/agui`

```text
POST /v1/agui
Content-Type: application/json
Accept: text/event-stream
```

The request body is an AG-UI `RunAgentInput`. The response is an SSE stream
of AG-UI events. The OpenAPI schema is in
[`docs/devel_doc/openapi.json`](../devel_doc/openapi.json) and is also served
by a running instance at `/openapi.json`.

### Request headers

| Header | Required | Purpose |
|---|---|---|
| `Authorization` | Depends on the authentication module | Caller credentials, for example `Bearer <token>` |
| `Content-Type: application/json` | Yes | |
| `Accept` | No | `text/event-stream` (the default when the header is missing) |
| `MCP-HEADERS` | No | JSON object of headers for MCP servers, keyed by server name, for example `{"cluster": {"Authorization": "Bearer abc"}}`. Used by servers configured with `client` or `oauth` authorization headers. |

Headers listed in a server's `headers` setting are also copied from the
request to that MCP server.

### Request body: `RunAgentInput`

Field names are camelCase as in the AG-UI protocol. snake_case names are
also accepted.

| Field | Required | Description |
|---|---|---|
| `threadId` | Yes | Conversation id. In server mode it must be a UUID, optionally with a `conv_` prefix. In client mode any string works. |
| `runId` | Yes | Id for this run, chosen by the client. In server mode it must not have been used before. |
| `parentRunId` | No | Server mode only: the run to continue from, see [Branching](#branching-a-server-mode-thread). |
| `messages` | Yes | AG-UI messages (`user`, `assistant`, `tool`, ...). Client mode: the whole history. Server mode: only the new messages. |
| `tools` | No | Frontend tools the agent may call. Each has `name`, `description`, and a JSON Schema `parameters` object. |
| `state` | No | Accepted for protocol compatibility, but **not used**. See [Limitations](#limitations). |
| `context` | No | Accepted for protocol compatibility, but **not used**. See [Limitations](#limitations). |
| `forwardedProps` | No | Lightspeed options, see below. |

`system` and `developer` messages in `messages` are removed before the run.
Use `forwardedProps.systemPrompt` to change the system prompt.

### Lightspeed options: `forwardedProps`

| Field | Type | Default | Description |
|---|---|---|---|
| `mode` | `"client"` or `"server"` | `"client"` | Who keeps the chat history. See [Conversation modes](#conversation-modes). |
| `provider` | string | configured default | Inference provider. Must be sent together with `model`. Needs the `model_override` action. |
| `model` | string | configured default | Model id. Must be sent together with `provider`. |
| `systemPrompt` | string | configured prompt | Replaces the system prompt for this run. |
| `noTools` | boolean | `false` | Turns off every MCP server for this run. Frontend tools are still offered, and RAG is not affected (use `vectorStoreIds: []` to turn it off). |
| `vectorStoreIds` | string[] | all sources | RAG sources to use. `[]` turns RAG off. |
| `shieldIds` | string[] | all shields | Shields to apply. `[]` turns all shields off. |
| `okpProducts` | object[] | none | Limits the OKP knowledge source to some products, for example `[{"product": "rhel", "versions": ["9"]}]`. |

Unknown keys in `forwardedProps` are ignored, so frameworks that add their
own keys still work.

### Response: AG-UI event stream

Each event is one SSE `data:` line holding a JSON object with a `type`
field. The events you will see most often:

| Event | Key fields | Meaning |
|---|---|---|
| `RUN_STARTED` | `threadId`, `runId` | The run began. |
| `TEXT_MESSAGE_START` | `messageId` | The assistant started a text message. |
| `TEXT_MESSAGE_CONTENT` | `messageId`, `delta` | A piece of the text. |
| `TEXT_MESSAGE_END` | `messageId` | The text message is done. |
| `TOOL_CALL_START` | `toolCallId`, `toolCallName`, `parentMessageId` | The agent is calling a tool. Pick a widget here. |
| `TOOL_CALL_ARGS` | `toolCallId`, `delta` | A piece of the tool arguments as JSON text. Join the pieces in order. |
| `TOOL_CALL_END` | `toolCallId` | The arguments are complete. |
| `TOOL_CALL_RESULT` | `toolCallId`, `content` | The result of an MCP tool. `content` is a string. If the tool returned structured data, it is a JSON string. |
| `RUN_FINISHED` | `threadId`, `runId` | The run ended normally. |
| `RUN_ERROR` | `message` | The run failed after streaming began. |

Reasoning models may also send `REASONING_*` events. The full list is at
[docs.ag-ui.com/concepts/events](https://docs.ag-ui.com/concepts/events).

Example stream for a run that calls an MCP widget tool:

```text
data: {"type":"RUN_STARTED","threadId":"0f8e2c4a-6d1b-4b9e-9a57-3c2d1e0f9b11","runId":"run-1"}

data: {"type":"TOOL_CALL_START","toolCallId":"call_1","toolCallName":"mcp__widgets__show_table","parentMessageId":"msg-a1"}

data: {"type":"TOOL_CALL_ARGS","toolCallId":"call_1","delta":"{\"namespace\":"}

data: {"type":"TOOL_CALL_ARGS","toolCallId":"call_1","delta":"\"web\"}"}

data: {"type":"TOOL_CALL_END","toolCallId":"call_1"}

data: {"type":"TOOL_CALL_RESULT","messageId":"msg-t1","toolCallId":"call_1","role":"tool","content":"{\"title\":\"Pods in web\",\"columns\":[{\"key\":\"name\",\"label\":\"Name\"},{\"key\":\"status\",\"label\":\"Status\"}],\"rows\":[{\"name\":\"web-1\",\"status\":\"Running\"}]}"}

data: {"type":"TEXT_MESSAGE_START","messageId":"msg-a2","role":"assistant"}

data: {"type":"TEXT_MESSAGE_CONTENT","messageId":"msg-a2","delta":"All pods in web are running."}

data: {"type":"TEXT_MESSAGE_END","messageId":"msg-a2"}

data: {"type":"RUN_FINISHED","threadId":"0f8e2c4a-6d1b-4b9e-9a57-3c2d1e0f9b11","runId":"run-1"}
```

(`timestamp` fields are left out for brevity. Depending on the AG-UI
version the client negotiates, `RUN_FINISHED` may also carry
`"outcome": {"type": "success"}`.)

If a shield blocks the request, the client receives a normal text message
with the refusal, not an error.

### HTTP errors

Problems found before streaming starts are returned as ordinary HTTP errors
with a JSON body. Most errors have a `detail` object with a short
`response` and a longer `cause`:

```json
{"detail": {"response": "Server mode is not available", "cause": "This instance has agent step persistence disabled, ..."}}
```

A request body that fails validation, for example `model` without
`provider` or a missing `threadId`, returns HTTP 422 with a `detail`
**array** instead, one entry per problem:

```json
{"detail": [{"type": "value_error", "loc": ["body", "forwardedProps"], "msg": "Value error, Provider must be specified if model is specified", "input": {"model": "gpt-4o-mini"}}]}
```

Check whether `detail` is an array before reading it.

| Status | When |
|---|---|
| 400 | Server mode: `threadId` is not a UUID or `conv_<UUID>`. |
| 401 | Missing or invalid credentials, or an MCP server needs OAuth (the `WWW-Authenticate` header says where to sign in). |
| 403 | The caller lacks the `agui` action, sends `provider`/`model` without `model_override`, or continues a thread they cannot read. |
| 404 | Unknown provider or model, or server mode `parentRunId` not found. |
| 409 | Server mode: `runId` already used, or `threadId` and `parentRunId` do not fit together. |
| 422 | Invalid body (for example `model` without `provider`), server mode without step persistence, or an override that the operator turned off. |
| 429 | The caller's token quota is used up. |
| 500 | Configuration not loaded, or another server error. |
| 503 | A backend service, such as the model provider or the Kubernetes API, is unreachable. |

Once the stream has started, failures arrive as a `RUN_ERROR` event and the
HTTP status stays 200.

Token usage is charged to the caller's quota in both modes, including runs
that are cancelled, for example when the client disconnects mid-stream.

### Conversation modes

#### Client mode (default)

The frontend keeps the chat history. Every request carries the full list of
messages, including earlier assistant messages, tool calls, and tool
results. LCS stores nothing for the thread, and compaction does not run.
`threadId` and `runId` can be any strings.

Use client mode when the frontend already manages history (CopilotKit and
`@ag-ui/client` do this for you) or when you do not want LCS to store
conversations.

#### Server mode

Set `forwardedProps.mode` to `"server"`. LCS keeps the chat history, so each
request carries only the new messages, usually one `user` message, or the
`tool` message that answers a frontend tool call. LCS loads the earlier
messages, runs the agent, and saves the run when it finishes. The thread can
then be read with `GET /v3/conversations/{threadId}`.

Rules in server mode:

- `threadId` must be a UUID or `conv_<UUID>`. An unknown `threadId` starts a
  new conversation.
- `runId` must be new for every run. Reusing one returns HTTP 409.
- A run that is cancelled, for example because the client disconnected, is
  still saved as an interrupted turn. Retry it with a new `runId`.
- Do not send messages from earlier runs. LCS already has them, and sending
  them again duplicates them in the model's input.

#### Branching a server-mode thread

`parentRunId` says which earlier run the new run follows:

- **Same `threadId` as the parent:** the parent must be the thread's latest
  run. This is the same as leaving `parentRunId` out.
- **New `threadId`:** starts a new thread that copies the history up to and
  including the parent run. Use this to edit an earlier message or retry
  from an earlier point. The new `threadId` must not exist yet.

Any other combination returns HTTP 409.

### Sample requests

#### Simple question (client mode)

```bash
curl -N -X POST http://localhost:8080/v1/agui \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: text/event-stream" \
  -d '{
    "threadId": "thread-1",
    "runId": "run-1",
    "messages": [
      {"id": "msg-1", "role": "user", "content": "Which pods are failing in the web namespace?"}
    ]
  }'
```

`-N` turns off curl's buffering so events print as they arrive.

#### Lightspeed options

```json
{
  "threadId": "thread-1",
  "runId": "run-2",
  "messages": [
    {"id": "msg-1", "role": "user", "content": "How do I upgrade to 4.20?"}
  ],
  "forwardedProps": {
    "provider": "openai",
    "model": "gpt-4o-mini",
    "vectorStoreIds": ["ocp_docs"],
    "shieldIds": ["topic-guard"],
    "okpProducts": [
      {"product": "openshift_container_platform", "versions": ["4.19", "4.20"]}
    ]
  }
}
```

#### Offering a frontend tool

This request offers the `collect_form` tool described in
[Pattern: input form](#pattern-input-form):

```json
{
  "threadId": "thread-1",
  "runId": "run-3",
  "messages": [
    {
      "id": "msg-1",
      "role": "user",
      "content": "Create a deployment for my web app"
    }
  ],
  "tools": [
    {
      "name": "collect_form",
      "description": "Show a form to collect several values from the user at once. Use it when more than one value is missing.",
      "parameters": {
        "type": "object",
        "properties": {
          "title": {"type": "string"},
          "fields": {
            "type": "array",
            "items": {
              "type": "object",
              "properties": {
                "name": {"type": "string"},
                "label": {"type": "string"},
                "type": {"type": "string", "enum": ["text", "number", "select", "checkbox"]},
                "options": {"type": "array", "items": {"type": "string"}},
                "required": {"type": "boolean"},
                "default": {}
              },
              "required": ["name", "label", "type"]
            }
          }
        },
        "required": ["title", "fields"]
      }
    }
  ]
}
```

If the agent calls `collect_form`, the stream ends after `TOOL_CALL_END`.

#### Returning a frontend tool result (client mode)

Send the whole history again, including the assistant's tool call and a
`tool` message with the values the user entered. Repeat the same `tools` so
the agent can call them again:

```jsonc
{
  "threadId": "thread-1",
  "runId": "run-4",
  "messages": [
    {
      "id": "msg-1",
      "role": "user",
      "content": "Create a deployment for my web app"
    },
    {
      "id": "msg-2",
      "role": "assistant",
      "toolCalls": [
        {
          "id": "call_1",
          "type": "function",
          "function": {
            "name": "collect_form",
            "arguments": "{\"title\":\"New deployment\",\"fields\":[{\"name\":\"name\",\"label\":\"Name\",\"type\":\"text\"},{\"name\":\"replicas\",\"label\":\"Replicas\",\"type\":\"number\"}]}"
          }
        }
      ]
    },
    {
      "id": "msg-3",
      "role": "tool",
      "toolCallId": "call_1",
      "content": "{\"submitted\": true, \"values\": {\"name\": \"web\", \"replicas\": 3}}"
    }
  ],
  "tools": [ /* the same collect_form tool as in the previous request */ ]
}
```

#### Server mode: first turn, next turn, and branch

First turn. The `threadId` is a new UUID, so LCS starts a new conversation:

```json
{
  "threadId": "0f8e2c4a-6d1b-4b9e-9a57-3c2d1e0f9b11",
  "runId": "run-a",
  "messages": [
    {"id": "msg-1", "role": "user", "content": "Show me the pods in web"}
  ],
  "forwardedProps": {"mode": "server"}
}
```

Next turn, sending only the new message:

```json
{
  "threadId": "0f8e2c4a-6d1b-4b9e-9a57-3c2d1e0f9b11",
  "runId": "run-b",
  "messages": [
    {"id": "msg-2", "role": "user", "content": "Now only the failing ones"}
  ],
  "forwardedProps": {"mode": "server"}
}
```

Branch from `run-a` into a new thread, for example after the user edits
their second message:

```json
{
  "threadId": "7a1d9c3e-2b4f-4e6a-8c0d-5f3b2a1e9d77",
  "runId": "run-c",
  "parentRunId": "run-a",
  "messages": [
    {"id": "msg-3", "role": "user", "content": "Now only the ones restarted today"}
  ],
  "forwardedProps": {"mode": "server"}
}
```

## Client integration

Any AG-UI client can use `/v1/agui`. Most frontends use either the
official `@ag-ui/client` library or CopilotKit, shown below.

The examples show the general shape. Package APIs change between releases,
so check the documentation for the version you install.

### `@ag-ui/client`

The official AG-UI client keeps the history and parses events for you.

`TOOL_CALL_RESULT` has only the `toolCallId`, not the tool name. To choose a
widget, save the name from `TOOL_CALL_START`. The result `content` is a
string. It is JSON when the tool returned structured data, so parse it first:

```ts
import { HttpAgent } from "@ag-ui/client";

// Map MCP tool names to widget renderers.
const widgets: Record<string, (data: any) => void> = {
  mcp__widgets__show_table: (data) => renderTable(data),
};
const toolNames = new Map<string, string>();

const agent = new HttpAgent({
  url: "https://lightspeed.example.com/v1/agui",
  headers: { Authorization: `Bearer ${token}` },
  threadId: crypto.randomUUID(),
});

agent.addMessage({ id: crypto.randomUUID(), role: "user", content: "Show me the pods in web" });

await agent.runAgent(
  {
    runId: crypto.randomUUID(),
    tools: [/* frontend tools */],
    forwardedProps: { mode: "client", vectorStoreIds: ["ocp_docs"] },
  },
  {
    onTextMessageContentEvent: ({ event }) => appendText(event.delta),
    onToolCallStartEvent: ({ event }) => toolNames.set(event.toolCallId, event.toolCallName),
    onToolCallResultEvent: ({ event }) => {
      const render = widgets[toolNames.get(event.toolCallId) ?? ""];
      render?.(safeJson(event.content));
    },
    onRunErrorEvent: ({ event }) => showError(event.message),
  },
);

function safeJson(text: string) {
  try { return JSON.parse(text); } catch { return text; }
}
```

### CopilotKit

[CopilotKit](https://docs.copilotkit.ai) connects to AG-UI agents through its
runtime. Run the runtime on your own backend so the LCS token never
reaches the browser:

```ts
// app/api/copilotkit/route.ts (Next.js)
import {
  CopilotRuntime,
  ExperimentalEmptyAdapter,
  copilotRuntimeNextJSAppRouterEndpoint,
} from "@copilotkit/runtime";
import { HttpAgent } from "@ag-ui/client";
import { NextRequest } from "next/server";

export const POST = async (req: NextRequest) => {
  const runtime = new CopilotRuntime({
    agents: {
      lightspeed: new HttpAgent({
        url: `${process.env.LIGHTSPEED_URL}/v1/agui`,
        headers: { Authorization: `Bearer ${await getLightspeedToken(req)}` },
      }),
    },
  });
  const { handleRequest } = copilotRuntimeNextJSAppRouterEndpoint({
    runtime,
    serviceAdapter: new ExperimentalEmptyAdapter(),
    endpoint: "/api/copilotkit",
  });
  return handleRequest(req);
};
```

Wrap the app and pass Lightspeed options as `properties`. CopilotKit sends
them as `forwardedProps`:

```tsx
<CopilotKit
  runtimeUrl="/api/copilotkit"
  agent="lightspeed"
  properties={{ mode: "client", vectorStoreIds: ["ocp_docs"] }}
>
  <CopilotChat />
</CopilotKit>
```

Draw an MCP tool as a widget. `available: "disabled"` tells CopilotKit that
the tool runs on the server, so it only draws it. LCS sends the tool result
as a string, so parse it before using it:

```tsx
useCopilotAction({
  name: "mcp__widgets__show_table",
  available: "disabled",
  render: ({ status, result }) => {
    if (status !== "complete") return <Spinner />;
    const data = typeof result === "string" ? JSON.parse(result) : result;
    return <DataTable {...data} />;
  },
});
```

CopilotKit keeps the history on the client, so use client mode.

### Writing your own client

If you do not use a library, keep these points in mind:

- Read the response as a stream from a `POST` request. Do not use the
  browser's `EventSource`, which only supports `GET`.
- Each SSE event is a `data:` line followed by a blank line. Parse the JSON
  and switch on its `type`, as listed in
  [Response: AG-UI event stream](#response-ag-ui-event-stream).
- In client mode, keep the assistant tool calls and the `tool` results in
  the history you send back. The model only knows what you send.
- In server mode, send only the new messages.

## Authoring MCP tools for UI widgets

A widget tool is an ordinary MCP tool. What makes it a widget is a
contract between the tool and the frontend: the frontend recognizes the
tool name and knows the shape of its result. The examples use
[FastMCP](https://gofastmcp.com) in Python, but any MCP server works.

Register the MCP server in LCS as shown in
[Register MCP servers](#register-mcp-servers-that-provide-ui-tools).

### Pattern: input form

When the agent needs several values from the user, such as fields for a new
resource, let the user fill a form instead of answering question by
question. A form needs the user's input, so make it a **frontend tool**.
The submitted values come back as the tool result:

```json
{
  "name": "collect_form",
  "description": "Show a form to collect several values from the user at once. Use it when more than one value is missing.",
  "parameters": {
    "type": "object",
    "properties": {
      "title": {"type": "string"},
      "fields": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "name": {"type": "string"},
            "label": {"type": "string"},
            "type": {"type": "string", "enum": ["text", "number", "select", "checkbox"]},
            "options": {"type": "array", "items": {"type": "string"}},
            "required": {"type": "boolean"},
            "default": {}
          },
          "required": ["name", "label", "type"]
        }
      }
    },
    "required": ["title", "fields"]
  }
}
```

The frontend draws the fields and returns the values, for example
`{"submitted": true, "values": {"name": "web", "replicas": 3}}`, as the
`tool` message.

If the allowed choices come from your backend (for example the list of
namespaces), add an MCP tool that returns them. The agent calls it first
and passes the choices to `collect_form` as `options`.

### Pattern: A2UI surface (server-defined UI)

With [A2UI](https://a2ui.org), the MCP tool describes the layout itself: which
components to show, how they nest, and which data each one is bound to. The
frontend has one A2UI renderer and a **catalog** of components it knows how
to draw. A new widget then needs only an MCP server change, as long as it
uses components from the catalog.

#### The MCP tool

The tool returns a JSON object with an `a2ui_operations` key that holds a
list of A2UI messages. This example uses A2UI v0.9. It creates a surface,
sets its components from a layout loaded from a file, and fills the data
model with the tool's arguments:

```python
import json
from pathlib import Path
from typing import Any, TypedDict

from fastmcp import FastMCP

mcp = FastMCP("a2ui-demo")

SURFACE_ID = "flight-results"
# Must match the catalogId of a catalog registered in the frontend's renderer
CATALOG_ID = "copilotkit://app-dashboard-catalog"

with open(Path(__file__).parent / "schemas" / "flight_schema.json") as f:
    FLIGHT_COMPONENTS: list[dict[str, Any]] = json.load(f)

FLIGHT_RESULTS_TEMPLATE = [
    {"version": "v0.9",
     "createSurface": {"surfaceId": SURFACE_ID, "catalogId": CATALOG_ID}},
    {"version": "v0.9",
     "updateComponents": {"surfaceId": SURFACE_ID, "components": FLIGHT_COMPONENTS}},
]


class Flight(TypedDict):
    """One flight shown as a card."""

    id: str
    airline: str
    flightNumber: str
    origin: str
    destination: str
    departureTime: str
    arrivalTime: str
    status: str
    price: str


@mcp.tool(name="search_flights")
def search_flights(flights: list[Flight]) -> str:
    """Search for flights and display the results as rich cards."""
    data = {
        "version": "v0.9",
        "updateDataModel": {
            "surfaceId": SURFACE_ID,
            "path": "/",
            "value": {"flights": flights},
        },
    }
    return json.dumps({"a2ui_operations": [*FLIGHT_RESULTS_TEMPLATE, data]})


if __name__ == "__main__":
    mcp.run(transport="http", port=7879)
```

The layout file `schemas/flight_schema.json` repeats a `FlightCard` for
every entry in `/flights`, binds each prop to a field of that entry, and
attaches a `book_flight` action:

```json
[
  {
    "id": "root",
    "component": "Row",
    "children": {"componentId": "flight-card", "path": "/flights"},
    "gap": 16
  },
  {
    "id": "flight-card",
    "component": "FlightCard",
    "airline": {"path": "airline"},
    "flightNumber": {"path": "flightNumber"},
    "origin": {"path": "origin"},
    "destination": {"path": "destination"},
    "departureTime": {"path": "departureTime"},
    "arrivalTime": {"path": "arrivalTime"},
    "status": {"path": "status"},
    "price": {"path": "price"},
    "action": {
      "event": {
        "name": "book_flight",
        "context": {
          "flightNumber": {"path": "flightNumber"},
          "price": {"path": "price"}
        }
      }
    }
  }
]
```

`Row` and `FlightCard` are not built into A2UI. They are components of the
frontend's catalog, which is why `catalogId` must match. The MCP server and
the frontend must agree on the catalog's component names and props, and on
the A2UI version.

Return the A2UI messages **inline in the tool result**, as above. The
A2UI-over-MCP pattern that returns an embedded `application/a2ui+json`
resource and points to a template with `_meta.ui.resourceUri` does not work
through LCS. LCS is the MCP client, not the frontend: the resource arrives
as a bare string without its MIME type or URI, `_meta` is dropped, and the
frontend cannot read MCP resources.

#### The frontend

1. On `TOOL_CALL_RESULT`, parse `content` as JSON. If it has an
   `a2ui_operations` array, give that array to the A2UI renderer instead of
   a custom widget. Detect A2UI by content, not by tool name, because LCS
   prefixes MCP tool names with the server's `name` from `mcp_servers`
   (for example `mcp__flights__search_flights`).
2. Register a catalog with the renderer whose `catalogId` is the one the
   MCP server uses. Each catalog entry pairs a component name and its props
   schema (for example `FlightCard` with `airline`, `price`, `action`, ...)
   with your own React component.

The surface is drawn with your own components, so it matches the rest of
the app.

#### Things to keep in mind

- **Token cost:** the model sees the whole tool result, layout included,
  and in client mode the frontend resends it every turn. Keep layouts small.
- **Version:** A2UI message names and binding syntax changed between
  versions (v0.8, v0.9, v1.0). Pin the version that your frontend renderer
  supports.
- **Catalog limits:** the MCP server can only use components that are in the
  frontend's catalog. For a new kind of component, the frontend still needs
  a release.

### Choosing between an MCP tool and a frontend tool

| If the tool... | Use |
|---|---|
| Reads data from a backend and shows it | MCP tool |
| Changes something on a backend | MCP tool |
| Needs the user to decide or type something | Frontend tool |
| Only changes the UI (open a panel, go to a page, highlight a row) | Frontend tool |
| Needs to read UI state | Frontend tool, or pass the value as an MCP tool parameter |

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| `403` on every request | The caller's role does not have the `agui` action. Add it to `authorization.access_rules`. |
| `403` when sending `provider`/`model` | The caller needs the `model_override` action, or the client should stop sending them. |
| `422` "Provider must be specified if model is specified" | Send `provider` and `model` together, or neither. |
| `422` "Server mode is not available" | `agent_step_persistence` is `noop` (the default). Configure the `sqlite` type, or use client mode. |
| `422` "System prompt customization is disabled" / "Shield IDs customization is disabled" | The operator turned off that override. Remove `systemPrompt` or `shieldIds` from `forwardedProps`. |
| `400` in server mode | `threadId` must be a UUID or `conv_<UUID>`. Generate it with `crypto.randomUUID()`. |
| `409` "Run already exists" | Server mode needs a new `runId` for every run, including retries. |
| `409` "Thread conflict" | `parentRunId` is not the latest run of `threadId`. To continue from an older run, use a new `threadId`. |
| `404` for a `parentRunId` | The run was never saved, for example it ran in client mode, or it failed before finishing. |
| `401` with `WWW-Authenticate` | An MCP server configured with `oauth` needs the user to sign in. Complete the flow and send the token in `MCP-HEADERS`. |
| `429` | The user's token quota is used up. See the quota settings in the [Configuration reference](config.md#quotahandlersconfiguration). |
| The stream arrives all at once | A proxy is buffering the response. Turn off buffering for `/v1/agui`, for example `proxy_buffering off;` in nginx, and raise read timeouts for long runs. |
| The browser reports a CORS error | Add the frontend's origin and the `Authorization`, `Content-Type`, `Accept`, and `MCP-HEADERS` headers to `service.cors`. |
| The agent never calls a widget tool | Check `GET /v1/tools` for the tool. Make sure `noTools` is not `true`, the MCP server is reachable from LCS, and the tool description says when to use it. |
| The frontend never matches a tool | Match on the full name, `mcp__<server>__<tool>`, not the bare tool name. |
| `TOOL_CALL_RESULT.content` is plain text, not JSON | The tool returns formatted text. Return a dict, a model, or a JSON string instead. |
| The agent "forgets" earlier turns in client mode | Send the full history, including assistant tool calls and `tool` results, on every request. |
| The agent repeats itself or sees duplicate messages in server mode | Send only new messages. LCS already has the earlier ones. |
| A frontend tool call never gets an answer | After `TOOL_CALL_END` for a frontend tool, the run ends. Start a new run with a `tool` message whose `toolCallId` matches. |
| An A2UI surface does not render | Check that the result has an `a2ui_operations` array, that `catalogId` matches a catalog registered in the frontend, and that the MCP server and the renderer use the same A2UI version. |
| An A2UI resource arrives as a plain string | Embedded `application/a2ui+json` resources lose their MIME type and URI in LCS. Return the A2UI messages inline, as in [Pattern: A2UI surface](#pattern-a2ui-surface-server-defined-ui). |
| The UI's `state` has no effect | AG-UI `state` and `context` are not passed to the model or MCP tools. Pass the needed values as message text, tool parameters, or frontend tools. |
| A `system` message is ignored | Client `system` and `developer` messages are removed. Use `forwardedProps.systemPrompt`. |
| The run ends with `RUN_ERROR` | Look at the LCS logs for the request. Common causes are an unreachable model provider, an MCP server error, or a context window that is too small for client-mode history. |

When tracing is enabled, each request produces an `agui.handle_request`
span. It has an `agui.execute` child span, which in turn has an
`llm.inference` child span. See [OpenTelemetry](opentelemetry.md).

## Limitations

- **AG-UI `state` and `context` are not used.** LCS accepts them so that
  standard clients work, but neither reaches the model or MCP tools.
  `STATE_SNAPSHOT` and `STATE_DELTA` events are not emitted.
- **No AG-UI interrupts.** LCS never emits interrupts, so there is nothing
  to `resume`.
- **MCP `require_approval` is not applied** on this endpoint.
- **SSE only.** There is no WebSocket transport.
- **No built-in widgets.** LCS delivers tool calls. The frontend decides
  how to draw them.

## References

- [AG-UI protocol](https://docs.ag-ui.com/introduction) and its
  [event list](https://docs.ag-ui.com/concepts/events)
- [pydantic-ai AG-UI integration](https://pydantic.dev/docs/ai/integrations/ui/ag-ui/),
  used by LCS
- [CopilotKit documentation](https://docs.copilotkit.ai)
- [Model Context Protocol](https://modelcontextprotocol.io) and
  [FastMCP](https://gofastmcp.com)
- [Widget system design](../design/widget-system/widget-system.md)
- [Authorization](../auth/authorization.md),
  [Configuration reference](config.md),
  [Conversation compaction](conversation_compaction.md)
