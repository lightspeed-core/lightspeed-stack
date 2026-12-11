# E2E Test Configuration Files

Lightspeed Stack end-to-end tests use **library mode only**: OGX runs in-process
with LCS. All scenario configs live under `library-mode/`.

## Library mode (unified config)

Configurations use the unified single-file format:

```yaml
ogx:
  use_as_library_client: true
  config:
    profile: run.yaml
```

The harness/CI copies the provider-specific run config
(`tests/e2e/configs/run-<environment>.yaml`) to `./run.yaml` in the repo root,
and the active `lightspeed-stack.yaml` is also copied to the repo root — so the
relative `profile:` path resolves to that materialized file, which the unified
synthesizer consumes as its baseline.

The `tests/e2e/configs/run-*.yaml` files are the synthesis profile for library
mode (provider matrix, vLLM on Konflux, etc.).

## Unified-mode fixtures

`unified-mode/library-mode/` holds YAML used by `unified-mode-*.feature` and by
`tests/integration/test_unified_mode_cli.py`. `unified-mode/server-mode/` remains
for **integration tests** that validate remote-`ogx.url` unified configs (not
used by behave E2E anymore).

## Config variants (`@cfg_*` tags)

Named configs merge compatible options and map to `@cfg_*` Behave tags so CI
can shard by config (fewer restarts per job). See
[grouped/README.md](grouped/README.md).

| Config | Purpose |
|--------|---------|
| `lightspeed-stack-default.yaml` | Default + inline RAG |
| `lightspeed-stack-authorized.yaml` | Authorization (noop-token) |
| `lightspeed-stack-negative.yaml` | No cache + invalid feedback storage |
| `lightspeed-stack-rbac.yaml` | RBAC (jwk-token auth) |
| `lightspeed-stack-rh-identity.yaml` | RH Identity header auth |
| `lightspeed-stack-skills.yaml` / `-skills-directory.yaml` | Agent skills |
| `lightspeed-stack-mcp.yaml` | All valid MCP servers (`mcp_servers_api`) |
| `lightspeed-stack-mcp-invalid.yaml` | Invalid MCP file token |
| `lightspeed-stack-mcp-api-auth.yaml` | MCP server API auth |
| `lightspeed-stack-mcp-{file,kubernetes,client,oauth}-auth.yaml` | Per-auth MCP (`mcp.feature`) |
| `lightspeed-stack-mcp-two-servers.yaml` | Two MCP servers in one request, both file-token (`mcp.feature`, LCORE-4782 regression) |
| `lightspeed-stack-byok-pdf.yaml` | BYOK PDF |
| `lightspeed-stack-okp-{offline,online}.yaml` | OKP inline RAG (`@cfg_okp`, Konflux) |
| `lightspeed-stack-okp-tool-{offline,online}.yaml` | OKP tool RAG (`@cfg_okp`, Konflux) |
| `lightspeed-stack-shields.yaml` | LCORE shields (`question_validity`, `redaction`, `granite_guardian`). CI points `granite_guardian` at `mock-guardian`. |
| `lightspeed-stack-quota.yaml` / `-quota-renewal.yaml` | Quota management (`quota.feature`): user and cluster limiters on SQLite, `/v1/infer` enforced per user id; renewal variant exercises scheduler on the user limiter only (cluster keeps a high initial balance). |

Bootstrap default: `lightspeed-stack.yaml`. Environment-specific:
`lightspeed-stack-rhelai.yaml`, `lightspeed-stack-rhoai.yaml` (library / vLLM).

For vLLM matrices, `inference.providers[].config` must set `base_url` / `api_key` from
`${env.VLLM_*}` so LCS **ProviderRegistry** (Pydantic AI) can start. The same block is
merged into synthesized OGX `providers.inference` (replacing the profile row); the
mounted `run-rhoai.yaml` / `run-rhelai.yaml` profile is not enough on its own.