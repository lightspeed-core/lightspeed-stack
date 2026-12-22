# Feature design: OGX config merge (unified `lightspeed-stack.yaml`)

|                    |                                                                                  |
|--------------------|----------------------------------------------------------------------------------|
| **Date**           | 2026-04-23                                                                       |
| **Component**      | Lightspeed Core Stack (src/models/config.py, src/ogx_configuration.py, src/client/ogx.py, src/lightspeed_stack.py, scripts/ogx-entrypoint.sh) |
| **Authors**        | Maxim Svistunov                                                                   |
| **Feature**        | [LCORE-836](https://redhat.atlassian.net/browse/LCORE-836)                       |
| **Spike**          | [ogx-config-merge-spike.md](ogx-config-merge-spike.md)           |
| **Links**          | LCORE-509 (Epic), LCORE-777 (Epic), LCORE-518 (prior spike, Closed), LCORE-779 (auto-regen, Closed) |

## What

This feature collapses the two Lightspeed Core configuration files —
`lightspeed-stack.yaml` (LCORE settings) and `run.yaml` (OGX
operational config) — into a single `lightspeed-stack.yaml`. At runtime,
LCORE synthesizes a full OGX `run.yaml` from high-level
operator-facing inputs (a top-level `inference.providers` list, plus a
`ogx.config` sub-section) and hands it to OGX (library
client or subprocess, mode-dependent).

Key shape:

- **Top-level high-level sections** for the common path. v1 ships
  `inference.providers` — added to the *existing* top-level `inference:`
  section (alongside its `default_model` / `default_provider`). These
  sit at the root of `lightspeed-stack.yaml`, not under `ogx`,
  so they survive a future backend change (Decision S5 in the spike).
  Future high-level sections (`rag`, `safety`, …) stay under
  `ogx.config` until proven backend-agnostic.
- `ogx.config.native_override` escape hatch — raw OGX
  schema, deep-merged with list replacement. Covers anything the
  high-level sections don't express.
- `ogx.config.profile` — path to a user-authored YAML that serves
  as the synthesis baseline.
- `ogx.config.baseline: default | byo-llm | empty` — pick
  LCORE's built-in baseline (includes a conditional OpenAI provider),
  the same baseline without that OpenAI row, or an empty dict (used by
  the migration tool for exact round-trip).
- Legacy two-file mode (`ogx.library_client_config_path` + external
  `run.yaml`) was preserved during a deprecation window (0.6, 0.7) and is
  removed in 0.8 (LCORE-3695); the deprecated `llama_stack` YAML-section
  alias is still accepted. Through the window it was mutually exclusive
  with the unified *synthesis inputs* (a non-empty
  `inference.providers`, a non-empty `vector_store.providers`, or an
  `ogx.config` block).

## Why

Two-file configuration multiplies the surface area for misconfiguration
and forces every downstream Lightspeed team (RHOAI, Konflux pipelines,
any product integrating LCORE) to understand OGX's full internal
schema. A single source of truth:

- Reduces the number of artifacts deployment tooling must manage
  (Helm values, ConfigMaps, Kustomize overlays).
- Lets downstream teams express their intent at a high level (e.g. "use
  OpenAI with these allowed models") rather than authoring raw LS
  provider entries.
- Preserves an escape hatch so edge cases don't block adoption.

LCORE-518 (closed) proved a generation PoC in principle; LCORE-779
(closed) made configuration regeneration automatic at startup. This
feature completes the picture by making `run.yaml` an implementation
detail that LCORE owns, not an operator-facing artifact.

## Requirements

- **R1:** `lightspeed-stack.yaml` using the unified schema (a non-empty
  top-level `inference.providers`, and/or a `ogx.config`
  sub-section) and no external `run.yaml` boots LCORE in both library and
  server modes and serves `/v1/query` successfully.
- **R2:** Legacy mode (`ogx.library_client_config_path` +
  external `run.yaml`) works unchanged through the deprecation window:
  fully functional with a startup deprecation WARN in 0.6 and 0.7,
  removed in 0.8 (Decision S2, confirmed 2026-05-20, schedule revised
  2026-08-24, removal shipped as LCORE-3695). Since 0.8 a configuration
  that sets the field fails at load time.
- **R3:** A configuration that sets `ogx.library_client_config_path`
  fails at configuration load time with a clear error message pointing
  to the migration tool. Through 0.7 this applied only when a synthesis
  input (`ogx.config`, `inference.providers`) was set next to it; since
  0.8 it applies to the field alone.
- **R4:** `lightspeed-stack --migrate-config --run-yaml X -c Y
  --migrate-output Z` produces a unified configuration from the legacy
  two-file pair. Running the migrated file drives OGX to
  byte-identical behavior as the original pair (dumb-mode lossless
  round-trip).
- **R5:** When `ogx.config.native_override` overlaps a key set
  by the high-level section or by the baseline, deep-merge semantics
  apply with list replacement (maps merge recursively; lists are
  replaced wholesale; scalars are replaced). The override wins over the
  baseline and the high-level expansion; enrichment (R7) applies after
  the merge, exactly as in legacy mode, where enrichment always
  post-processes the operator's final run.yaml (LCORE-3370).
- **R6:** Secrets that LCORE itself emits are never resolved on disk:
  `apply_high_level_inference` writes `${env.<VAR>}` references
  verbatim, and LCORE does not eagerly resolve env refs in the
  baseline or in `native_override` before writing. (Operators may
  still hand-write literal secrets into `native_override` or into a
  legacy `run.yaml` that is migrated through dumb mode — see the
  Security considerations section for the on-disk implications.)
- **R7:** Existing enrichment behavior (Azure Entra ID, BYOK RAG,
  Solr/OKP) produces the same result in unified mode as in legacy mode
  for equivalent inputs.
- **R8:** A profile referenced by a relative `profile:` path resolves
  against the directory of the loaded `lightspeed-stack.yaml`.
- **R9:** The unified schema (a) extends the existing top-level
  `InferenceConfiguration` with a `providers:
  list[UnifiedInferenceProvider]` field and (b) adds a
  `config: Optional[UnifiedOgxConfig]` field to
  `OgxConfiguration` (holding `baseline` / `profile` /
  `native_override`). Cross-field validation on the **root**
  `Configuration` model enforces mutual exclusion between the unified
  synthesis inputs and legacy mode, and all unified-mode models reject
  unknown fields (`extra="forbid"`).
- **R10:** The synthesized `run.yaml` is written to a persistent known
  path (overwritten each boot) with file mode `0600` (owner read/write
  only — the file may contain literal secrets when `native_override` or
  the dumb migration tool's output carries them; restrictive perms must
  be set on create, not left to umask). Path is logged at startup, and
  a CLI flag `--synthesized-config-output` lets operators override the
  location for debugging.
- **R11:** Shape detection determines mode. Unified mode is signalled by
  the presence of any *synthesis input* — a non-empty top-level
  `inference.providers`, a non-empty top-level `vector_store.providers`,
  or an `ogx.config` block; legacy mode, through 0.7, by
  `library_client_config_path`. An optional `config_format_version` field
  is accepted but must agree with the detected shape when present
  (`legacy` means "no synthesis input" since 0.8). See the "Mode
  detection" table under Architecture for the full matrix.

## Use Cases

- **U1:** As an operator setting up LCORE for the first time, I want to
  write one config file with high-level provider choices (OpenAI, Azure,
  …) so that I don't have to learn OGX's internal schema.
- **U2:** As a downstream team maintainer with an existing heavily
  customized `run.yaml`, I want a mechanical one-shot migration so that
  I can move to the unified format without re-expressing my edge cases.
- **U3:** As an operator whose deployment sits behind a vLLM serving
  stack not covered by the high-level schema, I want to drop my custom
  configuration into `native_override` and still benefit from the rest
  of the unified schema.
- **U4:** As a Lightspeed Core maintainer, I want a single authoritative
  place for docs, examples, and test configs so that downstream teams
  find the same patterns everywhere.
- **U5:** As a Red Hat release manager, I want legacy configs to keep
  working throughout a deprecation window so that downstream products
  can migrate on their own cadence.

## Acceptance test surface

Maps each requirement to one or more observable behaviors. This section
is the source-of-truth that drives the e2e-kickoff JIRA's `.feature`
files — authors read it to write Gherkin scenarios.

| Req | Observable behavior | Verified by |
|---|---|---|
| R1 | Unified config (top-level `inference.providers` and/or `ogx.config`, no external `run.yaml`) boots LCORE in library and server mode; `/liveness`, `/readiness`, `/v1/query` succeed | e2e |
| R2 | Through 0.7: legacy two-file config still boots and serves with one startup deprecation WARN. Since 0.8: a config that sets `library_client_config_path` fails at load | e2e (0.6, 0.7); unit + integration (0.8) |
| R3 | A config that sets `library_client_config_path` fails at load with an error naming `--migrate-config`; through 0.7 only next to a synthesis input, since 0.8 always | unit + integration |
| R4 | `--migrate-config` on a legacy pair yields a unified file driving byte-identical LS behavior; migrate→synthesize round-trips to the original `run.yaml` | e2e + unit (round-trip) |
| R5 | `native_override` overlapping a baseline/high-level key deep-merges: maps merge, lists replace wholesale, scalars replace | unit (parametric) + e2e (one scalar + one list key) |
| R6 | Synthesized `run.yaml` on disk carries `${env.FOO}` refs for LCORE-emitted secrets, never resolved values | e2e (inspect file) + unit |
| R7 | Enrichment (Azure Entra ID, BYOK RAG, Solr/OKP) yields the same synthesized result in unified mode as legacy for equivalent inputs | unit + integration (integration coverage tracked by LCORE-2747) |
| R8 | A relative `profile:` path resolves against the loaded `lightspeed-stack.yaml` directory; absolute paths always resolve | e2e + unit |
| R9 | Unknown fields rejected (`extra="forbid"`); root validator enforces synthesis-input ⊕ legacy mutual exclusion | unit |
| R10 | Synthesized file written to the persistent known path with mode `0600`, path logged at startup; `--synthesized-config-output` overrides the location | e2e (perms + path) + unit |
| R11 | Shape detection resolves unified vs legacy per the Mode-detection table; `config_format_version`, when set, must agree or load fails | unit + e2e |

## Architecture

### Overview

```text
lightspeed-stack.yaml (unified mode)
       │
       ▼
 ┌────────────────────────────┐
 │ Configuration load         │    Pydantic validation; mutual-exclusion
 │  src/configuration.py      │    check between the synthesis inputs
 │  src/models/config.py      │    (`inference.providers`, `config`)
 └────────────┬───────────────┘    and `library_client_config_path`.
              │ Configuration (typed)
              ▼
 ┌────────────────────────────┐   Baseline selection (profile / default /
 │ Synthesizer                │   byo-llm / empty) + high-level sections
 │  synthesize_configuration  │   + native_override deep-merge, then
 │  (ogx_config…)             │   enrichment (BYOK RAG, Solr/OKP, Azure).
 └────────────┬───────────────┘
              │ synthesized run.yaml (dict)
              ▼
  Library mode                       Server mode
  ────────────                       ───────────
  Write to deterministic path.       Written by LS container's entrypoint
  AsyncOGXAsLibraryClient     script (same synthesizer, same CLI,
  reads the path and initializes.    auto-detects unified via Python).
                                     `ogx stack run <path>` starts OGX.
                                     LCORE connects by URL.
```

### Trigger mechanism

At LCORE startup (library mode): if any synthesis input is present (a
non-empty top-level `inference.providers`, a non-empty top-level
`vector_store.providers`, or an `ogx.config` block), the synthesizer produces a `run.yaml` dict, writes it to disk,
and passes the path to the library client.

At OGX container startup (server mode): the container's
entrypoint script invokes
`python3 /opt/app-root/ogx_configuration.py -c <lightspeed-stack.yaml>
-i <run.yaml> -o /tmp/generated-run.yaml` (`-i` is used in legacy mode only). The Python CLI auto-detects unified vs legacy
by the same synthesis-input check; in unified mode it synthesizes and
writes the output; in legacy mode it performs in-place enrichment as
before.

### Mode detection

*Synthesis inputs* are the top-level high-level sections (a non-empty
`inference.providers` or a non-empty `vector_store.providers`; future
`rag`, …) and the `ogx.config` block. The loaded `lightspeed-stack.yaml` maps to a mode as follows:

| Shape | Mode |
|---|---|
| Any synthesis input | **Unified** — LCORE synthesizes `run.yaml` |
| `library_client_config_path` set at all | **Error** at load — points to `--migrate-config` (through 0.7: **Legacy**, external `run.yaml` used as-is, unless a synthesis input was set too) |
| Neither, remote `url` only | **Remote** — externally-managed LS, no synthesis (existing behavior) |
| Neither, library-client mode, no `url` | **Error** — nothing to run |

`url` is orthogonal to the synthesis/legacy split: it composes with
unified mode (server mode — the LS container synthesizes from the same
`lightspeed-stack.yaml`) and with the remote row above. The `inference:`
section always exists (it carries `default_model` / `default_provider`
defaults), so the unified signal is `inference.providers` being
**non-empty**, not the section merely being present. An optional
`config_format_version`, when set, must agree with the detected shape
(the lever for a future hard schema bump).

### Storage / data model changes

No persistent storage is added. The synthesized `run.yaml` is written
once per boot to a deterministic path; not a database. `src/data/
default_run.yaml` is a new package-shipped file, the built-in baseline
OGX configuration. Its `remote::openai` inference provider uses
OGX's `${env.OPENAI_API_KEY:+openai}` / `${env.OPENAI_API_KEY:=}`
conditional-provider idiom, so the built-in baseline contributes openai
only when `OPENAI_API_KEY` is set. Synthesis leaves those refs
unevaluated (R6); OGX resolves them at boot. With the key unset
or empty the provider is disabled (`provider_id` becomes `None`) and
the stack loads without `EnvVarError`. With the key set, the resolved
config matches the previous unconditional openai provider.

### Configuration

Top-level high-level sections plus a sub-section under the existing
`ogx` block:

```yaml
# Top-level inference config — the existing `inference:` section, extended
# with a `providers:` list (Decision S5). Backend-agnostic: it stays at the
# root, not under `ogx`, so it survives a future backend change.
inference:
  default_model: gpt-5.6-luna       # existing — query-time default routing
  default_provider: openai         # existing — query-time default routing
  providers:                       # NEW — high-level provider setup (synthesis input)
    - type: openai                 # mapped to remote::openai
      api_key_env: OPENAI_API_KEY
      allowed_models: [gpt-5.6-luna]
    - type: sentence_transformers

ogx:
  use_as_library_client: true
  # NOTE: library_client_config_path intentionally OMITTED in unified mode.
  # Setting a synthesis input (`inference.providers` or `config`) together
  # with `library_client_config_path` is a validation error.
  config:
    # Baseline selection (backend-specific knobs stay here)
    baseline: default              # default | byo-llm | empty; ignored if `profile` is set
                                   # since 0.8 `default` ships no LLM provider and
                                   # `byo-llm` is an alias of it (LCORE-3721)
    profile: ./my-profile.yaml     # optional; resolves relative to lightspeed-stack.yaml

    # Escape hatch — raw OGX schema, deep-merged with list replacement
    native_override:
      safety:
        excluded_categories: [spam]
```

Pydantic classes (see `src/models/config.py`):

```python
class UnifiedInferenceProvider(ConfigurationBase):
    type: Literal[
        "openai", "sentence_transformers", "azure", "vertexai",
        "watsonx", "vllm_rhaiis", "vllm_rhel_ai",
    ]
    api_key_env: Optional[str] = None
    allowed_models: Optional[list[str]] = None
    extra: dict[str, Any] = Field(default_factory=dict)


class InferenceConfiguration(ConfigurationBase):
    # Existing top-level section (query-time routing) — UNCHANGED fields:
    default_model: Optional[str] = None
    default_provider: Optional[str] = None
    # NEW (Decision S5): high-level provider setup, the synthesis input.
    # Empty list = not a synthesis input (legacy/remote still possible).
    providers: list[UnifiedInferenceProvider] = Field(default_factory=list)


class UnifiedOgxConfig(ConfigurationBase):
    # Backend-specific knobs only. Per Decision S5, the backend-agnostic
    # high-level sections (inference, ...) live at the root, NOT here.
    baseline: Literal["default", "empty", "byo-llm"] = "default"
    profile: Optional[str] = None
    native_override: dict[str, Any] = Field(default_factory=dict)


class OgxConfiguration(ConfigurationBase):
    # existing fields unchanged (url, api_key, use_as_library_client,
    # library_client_config_path, timeout)
    config: Optional[UnifiedOgxConfig] = None


class Configuration(ConfigurationBase):
    # The root lightspeed-stack.yaml model (existing). Relevant fields:
    inference: InferenceConfiguration = Field(default_factory=InferenceConfiguration)
    ogx: OgxConfiguration
    # ... other existing fields (name, service, ...) ...

    @model_validator(mode="after")
    def check_unified_vs_legacy(self) -> Self:
        # Synthesis inputs span the root (inference.providers) and the
        # nested ogx.config, so the check lives here, not on
        # OgxConfiguration.
        synthesis_input = (
            bool(self.inference.providers)
            or self.ogx.config is not None
        )
        legacy_input = self.ogx.library_client_config_path is not None
        if synthesis_input and legacy_input:
            raise ValueError("... mutually exclusive ... use --migrate-config")
        # ...legacy / remote checks preserved...
        return self
```

### API changes

None at the REST API surface. Internal API additions in
`src/ogx_configuration.py`:

- `synthesize_configuration(lcs_config, config_file_dir, default_baseline)
  -> dict` — the synthesis pipeline.
- `synthesize_to_file(lcs_config, output_file, config_file_dir) -> None` —
  synthesis + write.
- `migrate_config_dumb(run_yaml_path, lightspeed_yaml_path, output_path)
  -> None` — dumb-mode migration (lossless round-trip).
- `deep_merge_list_replace(base, overlay) -> dict` — merge helper.
- `apply_high_level_inference(ogx_config, inference)` — high-level expansion.
- `load_default_baseline() -> dict` — loads `src/data/default_run.yaml`.

CLI additions in `src/lightspeed_stack.py`:

- `--migrate-config` — invoke the migration tool.
- `--run-yaml <path>` — input for `--migrate-config`.
- `--migrate-output <path>` — output for `--migrate-config`.
- (recommended for R10) `--synthesized-config-output <path>` — override
  the default deterministic synthesis location.

The legacy CLI docstring in `create_argument_parser()` referencing the
removed `-g/-i/-o` flags is cleaned up as part of the docs JIRA.

### Error handling

- **Synthesis input + legacy set simultaneously**: raised during the
  root `Configuration.check_unified_vs_legacy` validator. Error message
  directs to `--migrate-config`.
- **Library mode with no synthesis input and no
  `library_client_config_path`**: raised during the same root validator.
  Error identifies the valid paths (populate `inference.providers` or a
  `ogx.config` block, or set `library_client_config_path`).
- **`profile:` path does not exist**: surfaced as `FileNotFoundError`
  from `open(profile_path)` during synthesis. The implementation JIRA
  should wrap this with context about where the path was resolved.
- **Unknown provider `type` in high-level inference**: rejected by the
  Pydantic `Literal` — operator sees a validation error naming the
  allowed types. Escape: use `native_override`.
- **Unknown fields in any unified-mode section**: rejected by
  `extra="forbid"` on `ConfigurationBase`.
- **OGX rejects the synthesized `run.yaml`**: surfaces as
  whatever LS itself raises (ValidationError from LS's own config
  parsing). The implementation JIRA should log the synthesized file path
  before handing to LS so operators can inspect what failed.

### Security considerations

- **High-level inference emits env refs, not literal secrets**:
  `apply_high_level_inference` writes `${env.<VAR>}` strings, never
  the resolved value. An operator authoring `lightspeed-stack.yaml`
  from scratch with only high-level keys produces synthesized output
  with no literal secrets on disk. LS itself resolves env refs to
  values in-memory at startup via `replace_env_vars()` in
  `ogx.core.library_client`.
- **`native_override` (and dumb-mode migration output) MAY carry
  literal secrets**: `native_override` is whatever raw YAML the
  operator drops in, and `migrate_config_dumb()` lifts an existing
  `run.yaml` verbatim — which may already contain `api_key: sk-...`
  if a downstream team baked the secret into their legacy file. The
  synthesized file therefore CANNOT be assumed secret-free.
- **Mandate `0600` on the synthesized file**: `synthesize_to_file()`
  must create the file with mode `0600` (owner read/write only) using
  an explicit create flag — not relying on umask. This bounds the
  blast radius when `native_override` or a migrated `run.yaml` does
  contain a literal secret. (See R10.)
- **Document env-refs as the recommended pattern**: the migration
  tool's `--help` and the migration doc should advise operators to
  replace literal secrets in their legacy `run.yaml` with
  `${env.<VAR>}` references either before migrating, or after
  migration inside the resulting `native_override` block.
- **`native_override` injection surface**: content is
  operator-controlled, so no new surface — same trust model as the
  existing `run.yaml`. LCORE does no template expansion other than
  LS's own `replace_env_vars()` step at load time.

### Migration / backwards compatibility

Coexistence mechanism, through 0.7: shape detection (see R11). Legacy
configs with `ogx.library_client_config_path` continued through the
deprecation window; since 0.8 they fail at load (LCORE-3695) and
`--migrate-config` converts them.

Two operator-facing migration paths (choose per deployment; "do nothing"
ended with 0.8):

| Path | Effort | Result |
|---|---|---|
| Lift-and-shift | seconds — `lightspeed-stack --migrate-config ...` | Single-file, byte-equivalent LS behavior |
| Re-express | hours+ | Single-file; high-level sections replace `native_override` |

Deprecation schedule (Decision S2, confirmed by @sbunciak 2026-05-20):
unified mode ships in 0.6 with legacy mode fully functional plus a
startup deprecation WARN (no breaking change); the legacy two-file path
is removed in 0.8.

Schedule revised 2026-08-24 (confirmed by @sbunciak): removal moves from
0.7 to 0.8. Removing in 0.7 would satisfy the Engineering Support
Agreement's one-minor-release deprecation phase only formally -- the
unified replacement is itself only completed in 0.7, so operators would
not have had a full release with a working migration path. Releases:
0.6 June 2026, 0.7 September 2026, 0.8 December 2026.

## Implementation Suggestions

### Key files and insertion points

| File | What to do |
|---|---|
| `src/models/config.py` | Add `UnifiedInferenceProvider`. Extend the existing `InferenceConfiguration` with `providers: list[UnifiedInferenceProvider]`. Add `UnifiedOgxConfig` (`baseline`/`profile`/`native_override`) and a `config` field on `OgxConfiguration`. Put the unified-vs-legacy `model_validator` on the **root** `Configuration` model (spans `inference.providers` + `ogx.*`). |
| `src/ogx_configuration.py` | Add `synthesize_configuration`, `deep_merge_list_replace`, `apply_high_level_inference`, `load_default_baseline`, `synthesize_to_file`, `migrate_config_dumb`, `PROVIDER_TYPE_MAP`, `DEFAULT_BASELINE_RESOURCE`. Update `main()` to auto-detect unified vs legacy. |
| `src/data/default_run.yaml` | New file — a thinner baseline than today's repo-root `run.yaml`. Notably do **not** reference `${env.EXTERNAL_PROVIDERS_DIR}` without a default (see "Findings discovered during PoC" in the spike doc). OpenAI is conditional on `OPENAI_API_KEY` (`${env.OPENAI_API_KEY:+openai}` / `${env.OPENAI_API_KEY:=}`). |
| `src/client/ogx.py` | In `_load_library_client`: branch on synthesis input (`bool(app_config.inference.providers) or config.config is not None`); use `_synthesize_library_config()` for unified mode (R10) and `_enrich_library_config` for legacy (`library_client_config_path`). |
| `src/lightspeed_stack.py` | Add `--migrate-config`, `--run-yaml`, `--migrate-output`, `--synthesized-config-output` flags. Add an early-exit branch in `main()` that dispatches to `migrate_config_dumb` when `--migrate-config` is set. Clean up stale docstring. |
| `scripts/ogx-entrypoint.sh` | No functional change — the Python CLI already auto-detects. Update the comment to document both modes. |
| `test.containerfile` | Copy `src/data/` into `/opt/app-root/data/` so `load_default_baseline()` resolves inside the LS container. |
| `docker-compose.yaml` | Provide a unified-mode variant (either a new compose file or env-var-switched mount list). Legacy compose continues to work. |

### Insertion point detail

**`synthesize_configuration` pipeline** (the core new function):

1. Resolve the backend-specific block `unified =
   lcs_config["ogx"].get("config")` — may be `None` when the
   operator set only top-level `inference.providers` (then baseline
   defaults to `default`, no profile, no `native_override`).
2. Baseline: if `unified` and `unified.profile` set → load that file.
   Else if `unified` and `unified.baseline == "empty"` → `{}`. Else →
   `default_baseline` arg or `load_default_baseline()`. Through 0.7 the
   selector `byo-llm` stripped the built-in conditional OpenAI inference
   row; since 0.8 the shipped file has no such row and `byo-llm` is an
   alias of `default` (LCORE-3721). `empty` and `profile:` are unchanged.
3. Run `dedupe_providers_vector_io` on the baseline.
4. If top-level `inference.providers` is non-empty →
   `apply_high_level_inference(ogx_config, lcs_config["inference"])`.
5. Unless the baseline is `empty` → `ensure_mcp_tool_runtime(ogx_config)`.
6. If `unified` and `unified.native_override` non-empty →
   `deep_merge_list_replace(ogx_config, native_override)`.
7. Apply existing enrichment, after the override merge (LCORE-3370):
   `enrich_azure_entra_id_inference`, `enrich_byok_rag`, `enrich_solr`,
   `enrich_vector_store`.
8. `dedupe_providers_vector_io` again.
9. Return the final dict.

**`_load_library_client` fork point** (in `src/client/ogx.py`). The check is
"is there a synthesis input?", which spans the root `inference.providers`
and `ogx.config`, so the client needs the root config (or a
precomputed flag) rather than only the `ogx` block:

```python
# app_config is the root Configuration; ls = app_config.ogx
synthesis_input = bool(app_config.inference.providers) or ls.config is not None
if synthesis_input:
    self._config_path = self._synthesize_library_config()
elif ls.library_client_config_path is not None:
    self._config_path = self._enrich_library_config(ls.library_client_config_path)
else:
    raise ValueError(...)  # caught by the root validator at load time; belt-and-suspenders here
```

### Config pattern

All new config classes extend `ConfigurationBase` (`extra="forbid"`).
Use `Field()` with defaults, title, and description for every attribute.
The unified-vs-legacy mutual-exclusion check is cross-field and spans the
root model's top-level `inference.providers` and the nested
`ogx.config` / `library_client_config_path`, so it lives as a
`@model_validator` on the **root** `Configuration` model (not on
`UnifiedOgxConfig` or `OgxConfiguration`). Within
`UnifiedOgxConfig` no cross-field validation is needed —
synthesis precedence is ordered and handled by the synthesizer.

Example config files live in `examples/profiles/` (two reference
profiles — one remote-provider, one inline-provider) and in
`examples/lightspeed-stack-unified.yaml` as the canonical "unified mode"
reference.

### Test patterns

- Framework: pytest + pytest-mock. Unit tests live in
  `tests/unit/test_ogx_synthesize.py` (synthesizer + migration)
  and `tests/unit/models/config/test_ogx_configuration.py`
  (schema validation).
- Merge semantics: parametric tests over scalar / map / list /
  type-mismatch / precedence cases.
- Round-trip test: migrate → synthesize → assert dict equality with the
  original `run.yaml`. Pattern already live in
  `test_migrate_then_synthesize_reproduces_run_yaml`.
- Schema validation tests: mutual exclusion, remote URL + config,
  library mode + config without legacy path.
- Feature-specific: provider_type map completeness test asserts every
  `Literal` value on `UnifiedInferenceProvider.type` has a
  `PROVIDER_TYPE_MAP` entry.
- e2e behave tests: migrate `tests/e2e/configuration/**` configs to
  unified form as part of LCORE-2342 (Migrate in-repo e2e / integration
  test configurations).

## Open Questions for Future Work

- **Smart migration mode** (`--migrate-config --smart`): factoring an
  existing `run.yaml` into high-level sections rather than dumping to
  `native_override`. Valuable ergonomic win; deferred because the
  factoring rules require careful design per provider type.
- **Additional high-level sections** beyond `inference` — `rag`,
  `safety`, `storage`, `tools`, `vector_stores`, etc. Add as real demand
  appears, not speculatively. Per Decision S5 and the Pydantic AI
  research, these stay under `ogx.config` (not lifted to the top
  level like `inference`) until proven backend-agnostic.
- **User-supplied profile directory**: `profile_dir: /etc/lcore/profiles/`
  with name-based lookup. Deferred to v2.
- **LS process supervision** (restart on crash, signal propagation,
  merged logs) — covered by LCORE-777 / LCORE-778, not this feature.
- **Dynamic reconfig / hot-reload** (live `POST /v1/rag` that adds a BYOK
  RAG without restart) — covered by LCORE-781, not this feature. OGX's
  lack of native hot-reload means any implementation requires
  supervised restart, which is out of scope here.
- **`config_format_version`** as an explicit schema version, accepted
  but not required. Will become load-bearing the first time the unified
  schema undergoes a real breaking change.
- **Validation pre-flight against the OGX schema**: today LCORE
  only validates its own schema; LS validates its own at startup.
  Introducing a pre-flight validator would catch bad synthesis earlier
  but creates a heavy dependency on LS internals.

## Changelog

| Date | Change | Reason |
|---|---|---|
| 2026-04-23 | Initial version | Spike completion |
| 2026-08-04 | R5: enrichment applies after the `native_override` merge | LCORE-3370 — migrated configs (run.yaml lifted into the override) replaced list-shaped enrichment artifacts wholesale, silently dropping BYOK/Solr providers, registered embedding models, and Azure `model_validation`; ordering now matches legacy, where the operator's run.yaml never beats enrichment |
| 2026-08-20 | Default baseline openai provider is conditional on `OPENAI_API_KEY` | LCORE-3607: `baseline: default` must load when the key is unset |
| 2026-08-21 | Add `baseline: byo-llm` (default_run.yaml minus the OpenAI row) | LCORE-3654: opt-in openai-free baseline |
| 2026-08-24 | Legacy two-file removal moves from 0.7 to 0.8 | Unified replacement only completed in 0.7; operators need a full release with a working migration path (confirmed by @sbunciak) |
| 2026-08-25 | `baseline: default`'s built-in OpenAI provider deprecated in 0.7, removed in 0.8 | LCORE-3696: `default` shipped in 0.6.0 GA, so the ESA one-minor deprecation phase applies (confirmed by @sbunciak) |
| 2026-12-10 | Legacy two-file path removed: the field is rejected at load, the client always synthesizes | LCORE-3695, the removal Decision S2 scheduled for 0.8 |
| 2026-12-21 | 0.8 compatibility: a legacy pair is converted in memory at every start with an ERROR line, and a configuration without `inference.providers` gets them derived from its OGX providers; both until OGX is removed | LCORE-6184 (#3532, #3537, #3539, #3540); removal tracked in LCORE-6194 |
| 2026-12-17 | Built-in OpenAI provider removed from `baseline: default`; `byo-llm` becomes an alias; synthesis warns when no LLM provider results | LCORE-3721, the removal LCORE-3696 scheduled for 0.8 |

## Appendix A — Worked example: legacy → unified migration

Given legacy:

```yaml
# run.yaml
version: 2
apis: [agents, inference, vector_io, ...]
providers:
  inference:
    - provider_id: openai
      provider_type: remote::openai
      config:
        api_key: ${env.OPENAI_API_KEY}
        allowed_models: ["${env.E2E_OPENAI_MODEL:=gpt-5.6-luna}"]
# ... more ...
```

```yaml
# lightspeed-stack.yaml (legacy pair; converted in memory at start since 0.8, see the 0.8 migration notes)
name: LCS
ogx:
  use_as_library_client: true
  library_client_config_path: ./run.yaml
# ... rest ...
```

Run:

```bash
lightspeed-stack --migrate-config \
  --run-yaml run.yaml \
  -c lightspeed-stack.yaml \
  --migrate-output lightspeed-stack-unified.yaml
```

Produces:

```yaml
# lightspeed-stack-unified.yaml
name: LCS
ogx:
  use_as_library_client: true
  # library_client_config_path is REMOVED
  config:
    baseline: empty
    native_override:
      version: 2
      apis: [agents, inference, vector_io, ...]
      providers:
        inference:
          - provider_id: openai
            provider_type: remote::openai
            config:
              api_key: ${env.OPENAI_API_KEY}
              allowed_models: ["${env.E2E_OPENAI_MODEL:=gpt-5.6-luna}"]
      # ... rest of run.yaml content under native_override ...
# ... rest of lightspeed-stack.yaml content ...
```

Operator uses the unified file directly and can delete the original
`run.yaml`. Subsequent re-expression (moving from `native_override` into
high-level sections) is optional and per-deployment.

## Appendix B — Reference profile example

```yaml
# examples/profiles/openai-remote.yaml
# A minimal profile for an OpenAI-backed remote OGX.
# Referenced via `ogx.config.profile: examples/profiles/openai-remote.yaml`.
version: 2
apis: [agents, inference, safety, tool_runtime, vector_io]
providers:
  inference:
    - provider_id: openai
      provider_type: remote::openai
      config:
        api_key: ${env.OPENAI_API_KEY}
        allowed_models: ["${env.OPENAI_MODEL:=gpt-5.6-luna}"]
    - provider_id: sentence-transformers
      provider_type: inline::sentence-transformers
# ... the rest is the same shape as a working run.yaml ...
```
