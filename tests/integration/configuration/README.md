# Integration test configuration

YAMLs used **only** by integration tests live here. The default stack shared with
unit tests remains at `tests/configuration/lightspeed-stack.yaml` (`test_config`
in `tests/integration/conftest.py`).

| File | Tests |
|------|--------|
| `lightspeed-stack-proper-name.yaml` | OpenAPI / middleware |
| `lightspeed-stack-quota-sqlite.yaml` | Quota limiters + scheduler (SQLite, env DB path) |
| `rh-identity-config.yaml` | RH Identity auth |

## E2E quota YAMLs (not duplicated here)

`test_quota_configuration.py` also loads
`tests/e2e/configuration/library-mode/lightspeed-stack-quota.yaml` and
`-quota-renewal.yaml` to catch drift from `quota.feature`. Those files stay in
the e2e tree for Behave; integration only asserts they still load with the
expected `quota_handlers` values.

Other config trees: `tests/configuration/` (shared fixtures), `tests/benchmarks/configuration/`, `tests/e2e/configuration/`.