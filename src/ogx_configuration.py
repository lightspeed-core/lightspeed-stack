"""OGX configuration enrichment and synthesis.

This module can be used in two ways:
1. As a script: `python ogx_configuration.py -c config.yaml`
2. As a module: `from ogx_configuration import generate_configuration`

Two related responsibilities live here:

- **Enrichment** (legacy mode): takes an operator-supplied ``run.yaml`` and
  layers dynamic values (BYOK RAG, Solr/OKP, Azure Entra ID) on top of it.
- **Synthesis** (unified mode, LCORE-2336): builds a complete ``run.yaml`` from
  high-level operator inputs in ``lightspeed-stack.yaml`` — a baseline (built-in
  default, byo-llm, a profile file, or empty), the same enrichment, the high-level
  ``inference.providers`` section, and a raw ``native_override`` deep-merged
  last. ``run.yaml`` becomes an implementation detail LCORE owns rather than an
  operator-facing artifact.
"""

# pylint: disable=too-many-lines

import copy
import os
import re
from argparse import ArgumentParser
from pathlib import Path
from typing import Any, Final, Optional
from urllib.parse import urljoin

import yaml
from ogx.core.stack import EnvVarError, replace_env_vars
from pydantic import SecretStr

import constants
from log import get_logger, setup_logging
from models.config import redact_secrets
from utils.checks import InvalidConfigurationError

logger = get_logger(__name__)


def ogx_config_section(lcs_config: dict[str, Any]) -> dict[str, Any]:
    """Return the OGX section from a raw lightspeed-stack.yaml dict.

    Accepts the canonical ``ogx`` key and the deprecated ``llama_stack`` alias.

    Parameters:
        lcs_config: Parsed lightspeed-stack.yaml contents.

    Returns:
        The OGX configuration mapping, or an empty dict when absent.

    """
    ogx = lcs_config.get("ogx")
    if isinstance(ogx, dict):
        return ogx
    llama_stack = lcs_config.get("llama_stack")
    if isinstance(llama_stack, dict):
        return llama_stack
    return {}


# Maps a UnifiedInferenceProvider.type (canonical, backend-agnostic vocabulary)
# to the OGX provider_type emitted by apply_high_level_inference. The
# completeness of this map against UnifiedInferenceProvider.type is asserted by
# a unit test so a new Literal value cannot be added without a mapping.
PROVIDER_TYPE_MAP: dict[str, str] = {
    "openai": "remote::openai",
    "ollama": "remote::ollama",
    "vllm": "remote::vllm",
    "sentence_transformers": "inline::sentence-transformers",
    "azure": "remote::azure",
    "vertexai": "remote::vertexai",
    "watsonx": "remote::watsonx",
    "vllm_rhaiis": "remote::vllm",
    "vllm_rhel_ai": "remote::vllm",
}

# Maps OGX provider_type -> config field name for the auth token.
# Providers not listed default to "api_key".
API_KEY_FIELD_MAP: dict[str, str] = {
    "remote::vllm": "api_token",
}

# High-level inference `type` values that serve embeddings rather than LLMs.
# Their `allowed_models` must not be registered as `llm` model resources,
# which would give Llama Stack a mis-typed model that routes incorrectly.
EMBEDDING_PROVIDER_TYPES: frozenset[str] = frozenset({"sentence_transformers"})

# Package-relative path to the built-in default baseline run.yaml shipped with
# LCORE, used when unified mode selects baseline "default" or "byo-llm" without
# a profile. Since 0.8 the two select the same file: the built-in OpenAI row
# that "byo-llm" used to strip is gone (LCORE-3721), and "byo-llm" stays as an
# alias so 0.7 configurations load unchanged.
DEFAULT_BASELINE_RESOURCE: Path = Path(__file__).parent / "data" / "default_run.yaml"

# Unevaluated provider_id of the OpenAI row the default baseline shipped
# through 0.7 (LCORE-3607). A profile authored from that baseline may still
# carry it, so a high-level ``{type: openai}`` keeps replacing the row instead
# of appending a second one.
CONDITIONAL_OPENAI_PROVIDER_ID: Final[str] = "${env.OPENAI_API_KEY:+openai}"

VECTOR_IO_TEMPLATES: dict[str, dict[str, Any]] = {
    "inline::faiss": {
        "persistence_backend": "{backend_name}",
        "persistence_namespace": "vector_io::faiss",
        "needs_storage_backend": True,
        "extra_fields": {},
    },
    "remote::pgvector": {
        "persistence_backend": "kv_default",
        "persistence_namespace": "vector_io::pgvector",
        "needs_storage_backend": False,
        "extra_fields": {
            "host": "${env.POSTGRES_HOST}",
            "port": "${env.POSTGRES_PORT}",
            "db": "${env.POSTGRES_DATABASE}",
            "user": "${env.POSTGRES_USER}",
            "password": "${env.POSTGRES_PASSWORD}",
        },
    },
}

BACKEND_TO_PROVIDER_TYPE: dict[str, str] = {
    "faiss": "inline::faiss",
    "pgvector": "remote::pgvector",
}


def _resolve_rag_type(brag: dict[str, Any]) -> str:
    """Resolve the full OGX provider type from a BYOK RAG dict.

    Parameters:
        brag (dict[str, Any]): A single BYOK RAG entry dict, expected to
            contain a ``backend`` key (e.g. ``"faiss"``, ``"pgvector"``).

    Returns:
        str: The fully-qualified OGX provider type
            (e.g. ``"inline::faiss"``, ``"remote::pgvector"``).

    """
    backend = brag.get("backend", constants.DEFAULT_RAG_BACKEND)
    return BACKEND_TO_PROVIDER_TYPE.get(backend, f"inline::{backend}")


class YamlDumper(yaml.Dumper):  # pylint: disable=too-many-ancestors
    """Custom YAML dumper with proper indentation levels."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        """Control the indentation level of formatted YAML output.

        Force block-style indentation for emitted YAML by ensuring the dumper
        never uses "indentless" indentation.

        Parameters:
        ----------
            flow (bool): Whether the YAML flow style is being used; forwarded
            to the base implementation.
            indentless (bool): Ignored — this implementation always enforces
            indented block style.

        """
        _ = indentless
        return super().increase_indent(flow, False)


# =============================================================================
# Enrichment: Azure Entra ID
# =============================================================================


def enrich_azure_entra_id_inference(
    ogx_config: dict[str, Any],
    azure_entra_id: Optional[dict[str, Any]],
) -> None:
    """Enrich remote::azure inference provider for Entra ID authentication.

    When Azure Entra ID is configured, the remote::azure inference provider is enriched
    with model_validation=false to defer model validation to runtime.

    Parameters:
        ogx_config (dict[str, Any]): Mutable OGX configuration dictionary to update.
        azure_entra_id (Optional[dict[str, Any]]): Lightspeed azure_entra_id block,
            or None.

    Returns:
        None: The configuration is modified in place.

    """
    if azure_entra_id is None:
        return

    inference_providers = ogx_config.get("providers", {}).get("inference", [])

    for provider in inference_providers:
        if provider.get("provider_type") != "remote::azure":
            continue

        provider_config = provider.setdefault("config", {})
        provider_config["model_validation"] = False
        logger.info(
            "Azure Entra ID: configured remote::azure provider with "
            "model_validation=false"
        )


# =============================================================================
# Enrichment: BYOK RAG
# =============================================================================


def _dedupe_vector_io_list(entries: list[Any]) -> list[dict[str, Any]]:
    """Keep the first dict per stripped ``provider_id``; keep entries without an id."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        raw_pid = item.get("provider_id")
        if raw_pid is None:
            out.append(item)
            continue
        key = str(raw_pid).strip()
        if not key:
            out.append(item)
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def dedupe_providers_vector_io(ogx_config: dict[str, Any]) -> None:
    """Collapse ``providers.vector_io`` to one entry per ``provider_id``."""
    if "providers" not in ogx_config or "vector_io" not in ogx_config["providers"]:
        return
    raw = ogx_config["providers"]["vector_io"]
    if not isinstance(raw, list):
        return
    ogx_config["providers"]["vector_io"] = _dedupe_vector_io_list(raw)


def construct_storage_backends_section(
    ogx_config: dict[str, Any], byok_rag: list[dict[str, Any]]
) -> dict[str, Any]:
    """Construct storage.backends section in OGX configuration file.

    Builds the storage.backends section for an OGX configuration by
    preserving existing backends and adding new ones for each BYOK RAG.

    Parameters:
    ----------
        ogx_config (dict[str, Any]): Existing OGX configuration mapping.
        byok_rag (list[dict[str, Any]]): List of BYOK RAG definitions.

    Returns:
    -------
        dict[str, Any]: The storage.backends dict with new backends added.

    """
    output: dict[str, Any] = {}

    # preserve existing backends
    if "storage" in ogx_config and "backends" in ogx_config["storage"]:
        output = ogx_config["storage"]["backends"].copy()

    # add new backends for each BYOK RAG (skip types that don't need one)
    added = 0
    for brag in byok_rag:
        if not brag.get("rag_id"):
            raise ValueError(f"BYOK RAG entry is missing required 'rag_id': {brag}")
        rag_type = _resolve_rag_type(brag)
        template = VECTOR_IO_TEMPLATES.get(rag_type, {})
        if not template.get("needs_storage_backend", True):
            continue
        rag_id = brag["rag_id"]
        backend_name = f"byok_{rag_id}_storage"
        output[backend_name] = {
            "type": "kv_sqlite",
            "db_path": brag.get("db_path", f".llama/{rag_id}.db"),
        }
        added += 1
    logger.info(
        "Added %s backends into storage.backends section, total backends %s",
        added,
        len(output),
    )
    return output


def construct_vector_stores_section(
    ogx_config: dict[str, Any], byok_rag: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Construct registered_resources.vector_stores section in OGX config.

    Builds the vector_stores section for an OGX configuration.

    Parameters:
    ----------
        ogx_config (dict[str, Any]): Existing OGX configuration mapping
        used as the base; existing `registered_resources.vector_stores` entries
        are preserved if present.
        byok_rag (list[dict[str, Any]]): List of BYOK RAG definitions to be added to
        the `vector_stores` section.

    Returns:
    -------
        list[dict[str, Any]]: The `vector_stores` list where each entry is a mapping with keys:
            - `vector_store_id`: identifier of the vector store (for OGX config)
            - `provider_id`: provider identifier prefixed with `"byok_"`
            - `embedding_model`: registered OGX model id
              (``sentence-transformers/byok_<rag_id>_embedding``), not the load path
            - `embedding_dimension`: embedding vector dimensionality

    """
    output = []

    # fill-in existing vector_stores entries from registered_resources
    if "registered_resources" in ogx_config:
        if "vector_stores" in ogx_config["registered_resources"]:
            output = ogx_config["registered_resources"]["vector_stores"].copy()

    # append new vector_stores entries, skipping duplicates
    # Resolve ${env.VAR} patterns so comparisons work when existing entries
    # use environment variable references and new entries have resolved values.
    existing_store_ids = {
        replace_env_vars(vs.get("vector_store_id", "")) for vs in output
    }
    added = 0
    for brag in byok_rag:
        if not brag.get("rag_id"):
            raise ValueError(f"BYOK RAG entry is missing required 'rag_id': {brag}")
        if not brag.get("vector_db_id"):
            raise ValueError(
                f"BYOK RAG entry is missing required 'vector_db_id': {brag}"
            )
        rag_id = brag["rag_id"]
        vector_db_id = brag["vector_db_id"]
        if vector_db_id in existing_store_ids:
            continue
        existing_store_ids.add(vector_db_id)
        added += 1
        # OGX registers BYOK embeddings as sentence-transformers/byok_<rag_id>_embedding
        # (see construct_models_section). Lookups must use that id, not the load path.
        output.append(
            {
                "vector_store_id": vector_db_id,
                "provider_id": f"byok_{rag_id}",
                "embedding_model": f"sentence-transformers/byok_{rag_id}_embedding",
                "embedding_dimension": brag.get("embedding_dimension"),
            }
        )
    logger.info(
        "Added %s items into registered_resources.vector_stores, total items %s",
        added,
        len(output),
    )
    return output


def construct_models_section(
    ogx_config: dict[str, Any], byok_rag: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Construct registered_resources.models section with embedding models.

    Adds embedding model entries for each BYOK RAG configuration.

    Parameters:
    ----------
        ogx_config (dict[str, Any]): Existing OGX configuration mapping.
        byok_rag (list[dict[str, Any]]): List of BYOK RAG definitions.

    Returns:
    -------
        list[dict[str, Any]]: The models list with embedding models added.

    """
    output: list[dict[str, Any]] = []

    # preserve existing models
    if "registered_resources" in ogx_config:
        if "models" in ogx_config["registered_resources"]:
            output = ogx_config["registered_resources"]["models"].copy()

    # add embedding models for each BYOK RAG
    for brag in byok_rag:
        if not brag.get("rag_id"):
            raise ValueError(f"BYOK RAG entry is missing required 'rag_id': {brag}")
        rag_id = brag["rag_id"]
        embedding_model = brag.get("embedding_model", constants.DEFAULT_EMBEDDING_MODEL)
        embedding_dimension = brag.get("embedding_dimension")

        # Skip if no embedding model specified
        if not embedding_model:
            continue

        # Strip sentence-transformers/ prefix if present
        provider_model_id = embedding_model
        provider_model_id = provider_model_id.removeprefix("sentence-transformers/")

        # Dedupe by generated model_id (not load path). Vector stores look up
        # sentence-transformers/byok_<rag_id>_embedding; shared paths still need
        # one alias per rag_id.
        model_id = f"byok_{rag_id}_embedding"
        if any(model.get("model_id") == model_id for model in output):
            continue

        output.append(
            {
                "model_id": model_id,
                "model_type": "embedding",
                "provider_id": "sentence-transformers",
                "provider_model_id": provider_model_id,
                "metadata": {
                    "embedding_dimension": embedding_dimension,
                },
            }
        )
    logger.info(
        "Added embedding models into registered_resources.models, total models %s",
        len(output),
    )
    return output


def _build_vector_io_config(
    rag_type: str, backend_name: str, extra_fields: dict[str, Any]
) -> dict[str, Any]:
    """Build the provider config dict from VECTOR_IO_TEMPLATES.

    Parameters:
        rag_type: OGX provider type (e.g. 'inline::faiss', 'remote::pgvector').
        backend_name: Storage backend name (used when template has '{backend_name}').
        extra_fields: Source values for template ``extra_fields`` (e.g. db_path,
            host/port/db/user/password). Used by BYOK and vector_store.providers.

    Returns:
        dict[str, Any]: Provider config mapping.

    Raises:
        ValueError: If ``rag_type`` is not present in VECTOR_IO_TEMPLATES.

    """
    template = VECTOR_IO_TEMPLATES.get(rag_type)
    if template is None:
        raise ValueError(
            f"Unsupported rag_type '{rag_type}'. "
            f"Supported types: {list(VECTOR_IO_TEMPLATES.keys())}"
        )
    persistence_backend = template["persistence_backend"].format(
        backend_name=backend_name
    )
    config: dict[str, Any] = {
        "persistence": {
            "namespace": template["persistence_namespace"],
            "backend": persistence_backend,
        }
    }
    for field, default in template.get("extra_fields", {}).items():
        value = extra_fields.get(field)
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if value is None or (isinstance(value, str) and not value.strip()):
            value = default
        config[field] = value
    return config


def construct_vector_io_providers_section(
    ogx_config: dict[str, Any], byok_rag: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Construct providers/vector_io section in OGX configuration file.

    Builds the providers/vector_io list for an OGX configuration by
    preserving existing entries and appending providers derived from BYOK RAG
    entries.

    Parameters:
    ----------
        ogx_config (dict[str, Any]): Existing OGX configuration
        dictionary; if it contains providers.vector_io, those entries are used
        as the starting list.
        byok_rag (list[dict[str, Any]]): List of BYOK RAG specifications to convert
        into provider entries.

    Returns:
    -------
        list[dict[str, Any]]: The resulting providers/vector_io list containing
        the original entries (if any) plus one entry per item in `byok_rag`.
        Each appended entry has `provider_id` set to "byok_<vector_db_id>",
        `provider_type` set from the RAG item, and a `config` with `persistence`
        referencing the corresponding backend.

    """
    output: list[dict[str, Any]] = []

    if "providers" in ogx_config and "vector_io" in ogx_config["providers"]:
        raw = ogx_config["providers"]["vector_io"]
        if isinstance(raw, list):
            output = _dedupe_vector_io_list(raw)
        else:
            output = []

    existing_ids = {
        str(p["provider_id"]).strip()
        for p in output
        if p.get("provider_id") is not None and str(p["provider_id"]).strip()
    }

    added = 0
    for brag in byok_rag:
        if not brag.get("rag_id"):
            raise ValueError(f"BYOK RAG entry is missing required 'rag_id': {brag}")
        rag_id = str(brag["rag_id"]).strip()
        backend_name = f"byok_{rag_id}_storage"
        provider_id = f"byok_{rag_id}"
        if provider_id in existing_ids:
            continue
        existing_ids.add(provider_id)
        added += 1
        rag_type = _resolve_rag_type(brag)
        config = _build_vector_io_config(rag_type, backend_name, brag)
        output.append(
            {
                "provider_id": provider_id,
                "provider_type": rag_type,
                "config": config,
            }
        )
    logger.info(
        "Added %s items into providers/vector_io section, total items %s",
        added,
        len(output),
    )
    return output


def enrich_byok_rag(ogx_config: dict[str, Any], byok_rag: list[dict[str, Any]]) -> None:
    """Enrich OGX config with BYOK RAG settings.

    Args:
        ogx_config: OGX configuration dict (modified in place)
        byok_rag: List of BYOK RAG configurations

    """
    if len(byok_rag) == 0:
        logger.info("BYOK RAG is not configured: skipping")
        dedupe_providers_vector_io(ogx_config)
        return

    logger.info("Enriching OGX config with BYOK RAG")

    # Add storage backends
    if "storage" not in ogx_config:
        ogx_config["storage"] = {}
    ogx_config["storage"]["backends"] = construct_storage_backends_section(
        ogx_config, byok_rag
    )

    # Add vector_io providers
    if "providers" not in ogx_config:
        ogx_config["providers"] = {}
    ogx_config["providers"]["vector_io"] = construct_vector_io_providers_section(
        ogx_config, byok_rag
    )

    # Add registered vector stores
    if "registered_resources" not in ogx_config:
        ogx_config["registered_resources"] = {}
    ogx_config["registered_resources"]["vector_stores"] = (
        construct_vector_stores_section(ogx_config, byok_rag)
    )

    # Add embedding models
    ogx_config["registered_resources"]["models"] = construct_models_section(
        ogx_config, byok_rag
    )


# =============================================================================
# Enrichment: vector_store
# =============================================================================


def _vector_store_provider_by_id(
    providers: list[dict[str, Any]], provider_id: Optional[str]
) -> Optional[dict[str, Any]]:
    """Return the provider entry matching ``provider_id``.

    Parameters:
        providers: High-level ``vector_store.providers`` entries.
        provider_id: Id from ``vector_store.default_provider``.

    Returns:
        Matching provider dict, or None when unset / not found.

    """
    if provider_id is None:
        return None
    cleaned = provider_id.strip()
    if not cleaned:
        return None
    for provider in providers:
        if str(provider.get("id", "")).strip() == cleaned:
            return provider
    return None


def _upsert_vsprov_embedding_model(
    ogx_config: dict[str, Any],
    provider_id: str,
    embedding_model: str,
    embedding_dimension: int,
) -> None:
    """Register or refresh a vsprov embedding model alias by model_id.

    Uses ``model_id`` ``vsprov_<provider_id>_embedding`` (not load path) so
    BYOK and ``vector_store`` can share a ``provider_model_id`` and both
    resolve. Re-enrichment updates path and metadata when the same
    ``model_id`` already exists.

    Parameters:
        ogx_config: OGX configuration modified in place.
        provider_id: Dynamic provider id used to name the model row.
        embedding_model: Configured embedding model path or id.
        embedding_dimension: Embedding vector dimensionality (required on
            validated ``vector_store.providers`` entries).

    """
    models = ogx_config.setdefault("registered_resources", {}).setdefault("models", [])
    model_id = f"vsprov_{provider_id}_embedding"
    provider_model_id = embedding_model.removeprefix("sentence-transformers/")
    entry = {
        "model_id": model_id,
        "model_type": "embedding",
        "provider_id": "sentence-transformers",
        "provider_model_id": provider_model_id,
        "metadata": {"embedding_dimension": embedding_dimension},
    }
    for index, model in enumerate(models):
        if model.get("model_id") == model_id:
            models[index] = entry
            return
    models.append(entry)


def _vsprov_fields_and_backend(
    product_type: str, provider_id: str, cfg: dict[str, Any]
) -> tuple[dict[str, Any], str, Optional[dict[str, Any]]]:
    """Build template extra fields and optional faiss storage backend.

    Parameters:
        product_type: Product type (``faiss`` or ``pgvector``).
        provider_id: Dynamic provider id.
        cfg: Nested provider ``config`` dict.

    Returns:
        Tuple of (extra_fields, backend_name, backend_entry_or_None).

    Raises:
        ValueError: If ``product_type`` is not a supported vector-store
            provider type.

    """
    backend_name = f"vsprov_{provider_id}_storage"
    if product_type == "faiss":
        return (
            {"db_path": cfg["path"]},
            backend_name,
            {"type": "kv_sqlite", "db_path": cfg["path"]},
        )
    if product_type == "pgvector":
        return (
            {
                "host": cfg.get("host"),
                "port": cfg.get("port"),
                "db": cfg.get("db"),
                "user": cfg.get("user"),
                "password": cfg.get("password"),
            },
            backend_name,
            None,
        )
    raise ValueError(
        f"Unsupported vector_store.providers type '{product_type}'. "
        f"Supported types: {list(BACKEND_TO_PROVIDER_TYPE)}"
    )


def _replace_or_append_vector_io(
    vector_io: list[dict[str, Any]],
    existing_ids: set[str],
    provider_entry: dict[str, Any],
) -> None:
    """Replace a vector_io entry with the same provider_id, else append.

    Parameters:
        vector_io: Mutable providers.vector_io list.
        existing_ids: Set of provider_ids already present (updated on append).
        provider_entry: New provider entry to install.

    """
    provider_id = provider_entry["provider_id"]
    if provider_id not in existing_ids:
        vector_io.append(provider_entry)
        existing_ids.add(provider_id)
        return

    for index, existing in enumerate(vector_io):
        if isinstance(existing, dict) and existing.get("provider_id") == provider_id:
            logger.info(
                "Replacing existing vector_io provider with "
                "provider_id=%r from vector_store.providers",
                provider_id,
            )
            vector_io[index] = provider_entry
            return


def _apply_vector_stores_defaults(
    ogx_config: dict[str, Any], designated: dict[str, Any]
) -> None:
    """Write vector_stores.default_* from the designated provider entry.

    Parameters:
        ogx_config: OGX configuration modified in place.
        designated: Provider entry selected by ``vector_store.default_provider``.

    """
    vector_stores = ogx_config.get("vector_stores")
    if not isinstance(vector_stores, dict):
        vector_stores = {}
        ogx_config["vector_stores"] = vector_stores
    provider_id = str(designated["id"]).strip()
    vector_stores["default_provider_id"] = provider_id
    # Match _upsert_vsprov_embedding_model model_id; OGX validates
    # provider_id/model_id against registered models, not the load path.
    if designated.get("embedding_model"):
        vector_stores["default_embedding_model"] = {
            "provider_id": "sentence-transformers",
            "model_id": f"vsprov_{provider_id}_embedding",
        }


def _enrich_one_vector_store_provider(
    entry: dict[str, Any],
    backends: dict[str, Any],
    vector_io: list[Any],
    existing_ids: set[str],
    ogx_config: dict[str, Any],
) -> None:
    """Enrich LS config for a single ``vector_store.providers`` entry.

    Parameters:
        entry: One high-level provider dict from Lightspeed config.
        backends: ``storage.backends`` map (modified in place for faiss).
        vector_io: ``providers.vector_io`` list (modified in place).
        existing_ids: Known ``provider_id`` values already in ``vector_io``.
        ogx_config: Full OGX config (for embedding model registration).

    """
    provider_id = str(entry["id"]).strip()
    product_type = entry["type"]
    ogx_provider_type = BACKEND_TO_PROVIDER_TYPE[product_type]
    extra_fields, backend_name, backend_entry = _vsprov_fields_and_backend(
        product_type, provider_id, entry.get("config") or {}
    )
    if backend_entry is not None:
        backends[backend_name] = backend_entry

    _replace_or_append_vector_io(
        vector_io,
        existing_ids,
        {
            "provider_id": provider_id,
            "provider_type": ogx_provider_type,
            "config": _build_vector_io_config(
                ogx_provider_type, backend_name, extra_fields
            ),
        },
    )

    embedding_model = entry.get("embedding_model")
    embedding_dimension = entry.get("embedding_dimension")
    if embedding_model and embedding_dimension is not None:
        _upsert_vsprov_embedding_model(
            ogx_config,
            provider_id=provider_id,
            embedding_model=embedding_model,
            embedding_dimension=embedding_dimension,
        )


def enrich_vector_store(
    ogx_config: dict[str, Any],
    vector_store: Optional[dict[str, Any]] = None,
) -> None:
    """Enrich LS config with dynamic vector-store provider capacity.

    Appends or replaces ``providers.vector_io`` entries and faiss storage
    backends, registers embedding models when needed, and writes
    ``vector_stores.default_provider_id`` / ``default_embedding_model`` from
    ``vector_store.default_provider``. Does not register
    ``registered_resources.vector_stores``.

    Parameters:
        ogx_config: OGX configuration dictionary (modified in place).
        vector_store: High-level ``vector_store`` section
            (``default_provider`` + ``providers``) as a dict.

    """
    vector_store = vector_store or {}
    providers = vector_store.get("providers") or []
    if not providers:
        logger.debug("vector_store.providers not configured: skipping")
        dedupe_providers_vector_io(ogx_config)
        return

    backends = ogx_config.setdefault("storage", {}).setdefault("backends", {})
    providers_section = ogx_config.setdefault("providers", {})
    vector_io = providers_section.get("vector_io")
    if not isinstance(vector_io, list):
        vector_io = []
        providers_section["vector_io"] = vector_io
    ogx_config.setdefault("registered_resources", {}).setdefault("models", [])

    existing_ids = {
        str(entry.get("provider_id")).strip()
        for entry in vector_io
        if isinstance(entry, dict) and entry.get("provider_id")
    }

    for entry in providers:
        _enrich_one_vector_store_provider(
            entry, backends, vector_io, existing_ids, ogx_config
        )

    designated = _vector_store_provider_by_id(
        providers, vector_store.get("default_provider")
    )
    if designated is not None:
        _apply_vector_stores_defaults(ogx_config, designated)

    dedupe_providers_vector_io(ogx_config)


# =============================================================================
# Enrichment: Solr
# =============================================================================


def enrich_solr(  # pylint: disable=too-many-locals,too-many-statements,too-many-branches
    ogx_config: dict[str, Any],
    rag_config: dict[str, Any],
    okp_config: dict[str, Any],
) -> None:
    """Enrich OGX config with Solr settings.

    Parameters:
        ogx_config: OGX configuration dict (modified in place)
        rag_config: RAG configuration dict. Used keys:
            - inline (list[str]): inline RAG IDs
            - tool (list[str]): tool RAG IDs
        okp_config: OKP configuration dict. Used keys:
            - chunk_filter_query (str): Solr filter query for chunk retrieval
            - rhokp_url (str): OKP/Solr base URL (e.g. from ${env.RH_SERVER_OKP})

    """
    inline_ids = rag_config.get("inline") or []
    tool_ids = rag_config.get("tool") or []
    okp_enabled = constants.OKP_RAG_ID in inline_ids or constants.OKP_RAG_ID in tool_ids

    if not okp_enabled:
        logger.info("OKP is not enabled: skipping")
        return

    user_filter = okp_config.get("chunk_filter_query")
    chunk_filter_query = (
        f"{constants.SOLR_CHUNK_FILTER_QUERY} AND {user_filter}"
        if user_filter
        else constants.SOLR_CHUNK_FILTER_QUERY
    )

    rhokp_raw = okp_config.get("rhokp_url")
    base_url_raw = (
        str(rhokp_raw) if rhokp_raw is not None else constants.RH_SERVER_OKP_DEFAULT_URL
    )
    # Resolve environment variables in the URL (e.g., ${env.RH_SERVER_OKP})
    base_url = replace_env_vars(base_url_raw)
    solr_url = urljoin(base_url, "/solr")

    logger.info("Enriching OGX config with OKP")

    # run-ci.yaml comments this out; Solr is a remote provider and needs providers.d.
    if "external_providers_dir" not in ogx_config:
        ogx_config["external_providers_dir"] = (
            "${env.EXTERNAL_PROVIDERS_DIR:=/opt/app-root/providers.d}"
        )
        logger.info(
            "Added external_providers_dir to OGX config for remote provider resolution"
        )

    # Add vector_io provider for Solr
    if "providers" not in ogx_config:
        ogx_config["providers"] = {}
    if "vector_io" not in ogx_config["providers"]:
        ogx_config["providers"]["vector_io"] = []

    # Add Solr provider if not already present
    existing_providers = [
        p.get("provider_id") for p in ogx_config["providers"]["vector_io"]
    ]
    if constants.SOLR_PROVIDER_ID not in existing_providers:
        collection_env = (
            f"${{env.SOLR_COLLECTION:={constants.SOLR_DEFAULT_VECTOR_STORE_ID}}}"
        )
        vector_field_env = (
            f"${{env.SOLR_VECTOR_FIELD:={constants.SOLR_DEFAULT_VECTOR_FIELD}}}"
        )
        content_field_env = (
            f"${{env.SOLR_CONTENT_FIELD:={constants.SOLR_DEFAULT_CONTENT_FIELD}}}"
        )
        embedding_model_env = (
            f"${{env.SOLR_EMBEDDING_MODEL:={constants.SOLR_DEFAULT_EMBEDDING_MODEL}}}"
        )
        embedding_dim_env = (
            f"${{env.SOLR_EMBEDDING_DIM:={constants.SOLR_DEFAULT_EMBEDDING_DIMENSION}}}"
        )
        ogx_config["providers"]["vector_io"].append(
            {
                "provider_id": constants.SOLR_PROVIDER_ID,
                "provider_type": "remote::solr_vector_io",
                "config": {
                    "solr_url": solr_url,
                    "collection_name": collection_env,
                    "vector_field": vector_field_env,
                    "content_field": content_field_env,
                    "embedding_model": embedding_model_env,
                    "embedding_dimension": embedding_dim_env,
                    "chunk_window_config": {
                        "chunk_parent_id_field": "parent_id",
                        "chunk_content_field": "chunk_field",
                        "chunk_index_field": "chunk_index",
                        "chunk_token_count_field": "num_tokens",
                        "chunk_online_source_url_field": "online_source_url",
                        "chunk_source_path_field": "source_path",
                        "parent_total_chunks_field": "total_chunks",
                        "parent_total_tokens_field": "total_tokens",
                        "chunk_filter_query": chunk_filter_query,
                        "chunk_family_fields": ["headings"],
                    },
                    "persistence": {
                        "namespace": constants.SOLR_DEFAULT_VECTOR_STORE_ID,
                        "backend": "kv_default",
                    },
                },
            }
        )
        logger.info("Added OKP provider to providers/vector_io")

    # Add vector store registration for Solr
    if "registered_resources" not in ogx_config:
        ogx_config["registered_resources"] = {}
    if "vector_stores" not in ogx_config["registered_resources"]:
        ogx_config["registered_resources"]["vector_stores"] = []

    # Add Solr vector store if not already present
    existing_stores = [
        vs.get("vector_store_id")
        for vs in ogx_config["registered_resources"]["vector_stores"]
    ]
    if constants.SOLR_DEFAULT_VECTOR_STORE_ID not in existing_stores:
        ogx_config["registered_resources"]["vector_stores"].append(
            {
                "vector_store_id": constants.SOLR_DEFAULT_VECTOR_STORE_ID,
                "provider_id": constants.SOLR_PROVIDER_ID,
                "embedding_model": constants.SOLR_EMBEDDING_MODEL_ID,
                "embedding_dimension": constants.SOLR_DEFAULT_EMBEDDING_DIMENSION,
            }
        )
        logger.info(
            "Added %s vector store to registered_resources",
            constants.SOLR_DEFAULT_VECTOR_STORE_ID,
        )

    # Add Solr embedding model to registered_resources.models if not already present
    if "models" not in ogx_config["registered_resources"]:
        ogx_config["registered_resources"]["models"] = []

    # Strip sentence-transformers/ prefix from constant for provider_model_id
    provider_model_id = constants.SOLR_DEFAULT_EMBEDDING_MODEL
    provider_model_id = provider_model_id.removeprefix("sentence-transformers/")

    # Check if already registered
    registered_models = ogx_config["registered_resources"]["models"]
    existing_model_ids = [m.get("provider_model_id") for m in registered_models]
    if provider_model_id not in existing_model_ids:
        # Build environment variable expression
        provider_model_env = f"${{env.SOLR_EMBEDDING_MODEL:={provider_model_id}}}"

        ogx_config["registered_resources"]["models"].append(
            {
                "model_id": constants.SOLR_EMBEDDING_MODEL_ID,
                "model_type": "embedding",
                "provider_id": "sentence-transformers",
                "provider_model_id": provider_model_env,
                "metadata": {
                    "embedding_dimension": constants.SOLR_DEFAULT_EMBEDDING_DIMENSION,
                },
            }
        )
        logger.info("Added OKP embedding model to registered_resources.models")

    # Propagate search_mode to OGX's top-level vector_stores config so that
    # rag.tool (file_search) uses keyword/hybrid instead of defaulting to
    # vector similarity — critical for air-gap environments without an
    # embedding model.
    okp_search_mode = okp_config.get("search_mode")
    if okp_search_mode:
        ogx_mode = constants.SOLR_SEARCH_MODE_MAP.get(okp_search_mode, okp_search_mode)
        # LCORE uses "semantic"; OGX uses "vector"
        if ogx_mode == "semantic":
            ogx_mode = "vector"
        if "vector_stores" not in ogx_config:
            ogx_config["vector_stores"] = {}
        chunk_params = ogx_config["vector_stores"].setdefault(
            "chunk_retrieval_params", {}
        )
        chunk_params["default_search_mode"] = ogx_mode
        logger.info(
            "Set vector_stores.chunk_retrieval_params.default_search_mode=%s",
            ogx_mode,
        )


# =============================================================================
# Synthesis: unified-mode run.yaml generation (LCORE-2336)
# =============================================================================


def load_default_baseline() -> dict[str, Any]:
    """Load LCORE's built-in default baseline OGX configuration.

    Returns:
        dict[str, Any]: The parsed contents of ``src/data/default_run.yaml``,
        the baseline used when unified mode selects ``baseline: default`` or
        ``baseline: byo-llm`` without a profile.

    Raises:
        OSError: If the shipped baseline file cannot be read.
        yaml.YAMLError: If the baseline file is not valid YAML.

    """
    with open(DEFAULT_BASELINE_RESOURCE, encoding="utf-8") as file:
        return yaml.safe_load(file)


def deep_merge_list_replace(
    base: dict[str, Any], overlay: dict[str, Any]
) -> dict[str, Any]:
    """Deep-merge ``overlay`` onto ``base`` with list-replacement semantics.

    Maps are merged recursively; lists and scalars from the overlay replace the
    corresponding value in the base wholesale (Decision T2). Neither argument is
    mutated — a new dict is returned.

    Parameters:
        base: The base mapping (e.g. the synthesized baseline so far).
        overlay: The mapping whose values take precedence (e.g. native_override).

    Returns:
        dict[str, Any]: A new merged mapping.

    """
    result = copy.deepcopy(base)
    for key, overlay_value in overlay.items():
        base_value = result.get(key)
        if isinstance(base_value, dict) and isinstance(overlay_value, dict):
            result[key] = deep_merge_list_replace(base_value, overlay_value)
        else:
            result[key] = copy.deepcopy(overlay_value)
    return result


def _matchable_provider_id(provider_id: Any) -> Any:
    """Return the provider_id used for high-level replace matching.

    The default baseline shipped openai as ``${env.OPENAI_API_KEY:+openai}``
    through 0.7 (R6: left unevaluated), and a profile written from it may
    still carry the row. Treat that literal as ``openai`` so a high-level
    ``{type: openai}`` replaces the row instead of appending.

    Parameters:
        provider_id: The raw ``provider_id`` from a baseline or emitted entry.

    Returns:
        ``openai`` when ``provider_id`` is the baseline conditional openai
        ref, otherwise ``provider_id`` unchanged.

    """
    if provider_id == CONDITIONAL_OPENAI_PROVIDER_ID:
        return "openai"
    return provider_id


def _replace_or_append_inference_provider(
    inference_list: list[Any], entry: dict[str, Any]
) -> None:
    """Replace an inference entry with the same provider_id, else append.

    Baseline ${env.OPENAI_API_KEY:+openai} matches as "openai" (LCORE-3607).

    Parameters:
        inference_list: Mutable providers.inference list.
        entry: New provider entry to install.

    """
    provider_id = entry["provider_id"]
    for index, existing in enumerate(inference_list):
        if not isinstance(existing, dict):
            continue
        existing_id = _matchable_provider_id(existing.get("provider_id"))
        if existing_id == provider_id:
            logger.info(
                "Replacing existing inference provider with "
                "provider_id=%r; a later high-level entry overwrote it",
                provider_id,
            )
            inference_list[index] = entry
            return
    inference_list.append(entry)


def _allowed_model_ids(allowed_model: Any) -> tuple[str, str]:
    """Return the local name and the backend id of one allowed_models entry.

    A string entry is both. A dictionary entry carries ``provider_model_id``
    and an optional ``name`` that defaults to it, as in ``AllowedModel``.

    Parameters:
        allowed_model: One raw ``allowed_models`` entry (string or dict).

    Returns:
        tuple[str, str]: ``(name, provider_model_id)``.

    """
    if isinstance(allowed_model, dict):
        provider_model_id = allowed_model["provider_model_id"]
        return allowed_model.get("name") or provider_model_id, provider_model_id
    return allowed_model, allowed_model


def _build_inference_entry(
    provider: dict[str, Any], emitted_id: str, ls_provider_type: str
) -> tuple[dict[str, Any], list[tuple[str, str]]]:
    """Build a providers.inference entry from one high-level provider.

    The OGX provider's ``allowed_models`` lists backend ids
    (``provider_model_id``), which is what OGX filters on.

    Parameters:
        provider: One high-level ``inference.providers`` entry.
        emitted_id: The provider_id to emit (explicit id or hyphenated type).
        ls_provider_type: Llama Stack provider_type from :data:`PROVIDER_TYPE_MAP`.

    Returns:
        tuple[dict[str, Any], list[tuple[str, str]]]: The provider entry, and
        its ``allowed_models`` as ``(name, provider_model_id)`` pairs (empty
        list when unset).

    """
    entry: dict[str, Any] = {
        "provider_id": emitted_id,
        "provider_type": ls_provider_type,
    }

    provider_config: dict[str, Any] = {}
    if provider.get("extra"):
        provider_config.update(provider["extra"])
    config_block = provider.get("config")
    if isinstance(config_block, dict):
        for key, value in config_block.items():
            if value is None:
                continue
            if key == "api_key":
                key_field = API_KEY_FIELD_MAP.get(ls_provider_type, "api_key")
                provider_config[key_field] = value
            else:
                provider_config[key] = value
    if provider.get("api_key_env"):
        key_field = API_KEY_FIELD_MAP.get(ls_provider_type, "api_key")
        provider_config[key_field] = "${env." + provider["api_key_env"] + "}"
    allowed_models = [
        _allowed_model_ids(model) for model in provider.get("allowed_models") or []
    ]
    if allowed_models:
        provider_config["allowed_models"] = [
            provider_model_id for _, provider_model_id in allowed_models
        ]
    if provider_config:
        entry["config"] = provider_config

    return entry, allowed_models


def _register_high_level_models(
    existing_models: list[Any],
    provider_id: str,
    allowed_models: list[tuple[str, str]],
) -> list[dict[str, Any]]:
    """Build LLM resource entries for allowed_models not already registered.

    Each allowed model is registered as an ``llm`` resource pointing at
    ``provider_id`` so it is usable even when the provider endpoint is
    unreachable at startup — Llama Stack's auto-discovery otherwise needs a
    live connection to list models.

    Deduplication is keyed on ``(provider_id, model_id)`` rather than the bare
    ``model_id``: Llama Stack scopes model identifiers by provider (it builds
    ``f"{provider_id}/{model_id}"``), so the same model name served by two
    providers is registered once per provider instead of being dropped for the
    second one.

    Parameters:
        existing_models: Models already in ``registered_resources.models``
            (baseline, native_override, BYOK, and any registered earlier in
            this synthesis pass); read only for deduplication, never mutated.
        provider_id: Emitted provider_id the models are served by.
        allowed_models: ``(name, provider_model_id)`` pairs to register; the
            name becomes the ``model_id``.

    Returns:
        New model resource dicts to append; empty when all are already known.

    """
    known = {
        (m.get("provider_id"), m.get("model_id"))
        for m in existing_models
        if isinstance(m, dict)
    }
    new_entries: list[dict[str, Any]] = []
    for model_name, provider_model_id in allowed_models:
        key = (provider_id, model_name)
        if key in known:
            logger.debug(
                "Model %r already registered for provider_id=%r; skipping",
                model_name,
                provider_id,
            )
            continue
        known.add(key)
        new_entries.append(
            {
                "model_id": model_name,
                "model_type": "llm",
                "provider_id": provider_id,
                "provider_model_id": provider_model_id,
            }
        )
    return new_entries


def _emitted_provider_id(provider: dict[str, Any]) -> str:
    """Return the provider_id emitted for one high-level provider entry.

    Parameters:
        provider: One high-level ``inference.providers`` entry.

    Returns:
        The provider_id to emit.

    """
    explicit_id = (provider.get("id") or "").strip()
    return explicit_id or provider["type"].replace("_", "-")


def apply_high_level_inference(
    ogx_config: dict[str, Any], inference: dict[str, Any]
) -> None:
    """Expand high-level ``inference.providers`` into OGX provider entries.

    Each high-level provider is mapped to an OGX ``providers.inference``
    entry via :data:`PROVIDER_TYPE_MAP`. The emitted ``provider_id`` is the
    optional explicit high-level ``id`` when set; otherwise the provider ``type``
    with underscores hyphenated, so an inline embedder declared as
    ``sentence_transformers`` becomes ``sentence-transformers`` and matches the
    baseline's ecosystem convention (e.g. the default embedding model reference).
    An entry whose ``provider_id`` already exists in the baseline (or was emitted
    by an earlier high-level entry) is replaced with an info log; new ones are
    appended. The baseline openai id ``${env.OPENAI_API_KEY:+openai}`` is matched
    as ``openai``, so high-level ``{type: openai}`` still replaces that row.
    Secrets are emitted as ``${env.<VAR>}`` references, never resolved
    values (R6).

    Each LLM provider's ``allowed_models`` is also registered as an LLM entry
    in ``registered_resources.models`` (deduped by ``(provider_id, model_id)``),
    so the model is usable even when the provider endpoint is unreachable at
    startup — Llama Stack's auto-discovery otherwise requires a live connection
    to list models. Embedding provider types (see :data:`EMBEDDING_PROVIDER_TYPES`)
    are skipped, since their models are not LLMs. Duplicate emitted provider ids
    are rejected upstream by ``InferenceConfiguration`` validation, so no
    same-id eviction is needed here.

    These registrations run before the ``native_override`` merge and
    ``registered_resources.models`` is a list, so an operator override that
    supplies its own ``models`` replaces them wholesale (R5 list-replacement
    precedence) — intended, so an override always wins.

    Parameters:
        ogx_config: The OGX configuration being synthesized (modified in
            place).
        inference: The root ``inference`` section as a dict; only its
            ``providers`` list is consumed here.

    Returns:
        None: ``ogx_config`` is modified in place.

    """
    providers = inference.get("providers") or []
    if not providers:
        return

    # Validate for duplicate emitted ids before mutating ogx_config.
    # InferenceConfiguration catches this at Pydantic load time, but callers
    # such as the CLI may pass raw dicts that bypass that validation.
    seen_ids: set[str] = set()
    for provider in providers:
        emitted = _emitted_provider_id(provider)
        if emitted in seen_ids:
            raise ValueError(
                f"duplicate inference provider id {emitted!r}: two "
                "inference.providers entries resolve to the same provider_id; "
                "set a distinct 'id' on one of them"
            )
        seen_ids.add(emitted)

    providers_section = ogx_config.setdefault("providers", {})
    inference_list = providers_section.setdefault("inference", [])
    # (emitted_id, allowed_models) pairs to register as LLM resources, collected
    # while emitting provider entries and applied after the loop.
    to_register: list[tuple[str, list[tuple[str, str]]]] = []

    for provider in providers:
        provider_type = provider["type"]
        emitted_id = _emitted_provider_id(provider)
        ls_provider_type = PROVIDER_TYPE_MAP[provider_type]
        entry, allowed_models = _build_inference_entry(
            provider, emitted_id, ls_provider_type
        )
        _replace_or_append_inference_provider(inference_list, entry)

        if not allowed_models:
            continue
        if provider_type in EMBEDDING_PROVIDER_TYPES:
            logger.debug(
                "Skipping LLM model registration for embedding provider "
                "type=%r (provider_id=%r)",
                provider_type,
                emitted_id,
            )
            continue
        to_register.append((emitted_id, allowed_models))

    # Bind (creating if needed) registered_resources.models only when there is
    # something to register, so a config that registers nothing keeps its
    # original shape instead of gaining an empty models block.
    if to_register:
        models_list = ogx_config.setdefault("registered_resources", {}).setdefault(
            "models", []
        )
        for emitted_id, allowed_models in to_register:
            models_list.extend(
                _register_high_level_models(models_list, emitted_id, allowed_models)
            )

    logger.info(
        "Applied %d high-level inference provider(s) to synthesized config",
        len(providers),
    )


def ensure_mcp_tool_runtime(ogx_config: dict[str, Any]) -> None:
    """Ensure the default MCP tool_runtime provider exists in ``ogx_config``.

    Adds ``tool_runtime`` to ``apis`` when missing, then appends the default
    ``model-context-protocol`` provider under ``providers.tool_runtime`` when
    no entry with that ``provider_id`` is already present. Existing entries
    (including ``rag-runtime``) are left untouched.

    Parameters:
        ogx_config: The OGX configuration being synthesized (modified
            in place).

    Returns:
        None: ``ogx_config`` is modified in place.

    """
    apis = ogx_config.setdefault("apis", [])
    if "tool_runtime" not in apis:
        apis.append("tool_runtime")

    providers_section = ogx_config.setdefault("providers", {})
    tool_runtime = providers_section.setdefault("tool_runtime", [])
    for existing in tool_runtime:
        if (
            isinstance(existing, dict)
            and existing.get("provider_id") == constants.MCP_TOOL_RUNTIME_PROVIDER_ID
        ):
            return

    tool_runtime.append(
        {
            "provider_id": constants.MCP_TOOL_RUNTIME_PROVIDER_ID,
            "provider_type": constants.MCP_TOOL_RUNTIME_PROVIDER_TYPE,
            "config": {},
        }
    )
    logger.info(
        "Added MCP tool_runtime provider provider_id=%r",
        constants.MCP_TOOL_RUNTIME_PROVIDER_ID,
    )


def _resolve_profile_path(profile: str, config_file_dir: Optional[str]) -> Path:
    """Resolve a ``profile:`` path against the loaded config's directory (R8).

    Absolute paths are returned as-is. Relative paths resolve against
    ``config_file_dir`` (the directory of the loaded ``lightspeed-stack.yaml``)
    when provided, otherwise against the current working directory.

    Parameters:
        profile: The profile path as written in the config.
        config_file_dir: Directory of the loaded ``lightspeed-stack.yaml``.

    Returns:
        Path: The resolved profile path.

    """
    path = Path(profile)
    if not path.is_absolute() and config_file_dir is not None:
        path = Path(config_file_dir) / path
    return path


def _llm_inference_entries(ogx_config: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the inference providers that are not embedding providers.

    Parameters:
        ogx_config: The synthesized OGX configuration.

    Returns:
        The inference provider entries whose type is not an embedding
        provider type, in their order.

    """
    providers = ogx_config.get("providers")
    if not isinstance(providers, dict):
        return []
    inference = providers.get("inference")
    if not isinstance(inference, list):
        return []
    return [
        entry
        for entry in inference
        if isinstance(entry, dict)
        and str(entry.get("provider_type", ""))
        .rsplit("::", maxsplit=1)[-1]
        .replace("-", "_")
        not in EMBEDDING_PROVIDER_TYPES
    ]


def synthesize_configuration(  # pylint: disable=too-many-locals
    lcs_config: dict[str, Any],
    config_file_dir: Optional[str] = None,
    default_baseline: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Synthesize a full OGX ``run.yaml`` dict from a unified config.

    Implements the unified-mode synthesis pipeline: select a baseline (profile
    file, empty, byo-llm, or the built-in default), expand the high-level
    ``inference.providers`` section, ensure the default MCP tool_runtime
    provider when the baseline was not empty, deep-merge the raw
    ``native_override`` (R5: it wins over the baseline and the high-level
    expansion), and apply the existing enrichment (Azure Entra ID, BYOK RAG,
    vector_store, Solr/OKP) last — matching legacy mode, where enrichment
    always post-processes the operator's final run.yaml (R7, LCORE-3370).

    Parameters:
        lcs_config: The full ``lightspeed-stack.yaml`` parsed into a dict.
        config_file_dir: Directory of the loaded ``lightspeed-stack.yaml``,
            used to resolve a relative ``profile:`` path (R8).
        default_baseline: Optional pre-loaded baseline dict; when omitted and a
            default baseline is needed, :func:`load_default_baseline` is used.

    Returns:
        dict[str, Any]: The synthesized OGX configuration.

    """
    unified = ogx_config_section(lcs_config).get("config")

    # 1-2. Select the baseline.
    baseline_was_empty = False
    loaded_shipped_baseline = False
    if unified and unified.get("profile"):
        profile_path = _resolve_profile_path(unified["profile"], config_file_dir)
        logger.info("Loading synthesis baseline from profile %s", profile_path)
        with open(profile_path, encoding="utf-8") as file:
            baseline = yaml.safe_load(file) or {}
    elif unified and unified.get("baseline") == "empty":
        logger.info("Synthesizing from an empty baseline")
        baseline_was_empty = True
        baseline = {}
    else:
        # default, omitted, or byo-llm: start from default_run.yaml.
        loaded_shipped_baseline = True
        baseline = (
            default_baseline
            if default_baseline is not None
            else load_default_baseline()
        )

    ogx_config: dict[str, Any] = copy.deepcopy(baseline)

    # The shipped baseline carries no LLM provider since 0.8 (LCORE-3721):
    # "default" and "byo-llm" are the same file, the OpenAI row that 0.6 and
    # 0.7 shipped under "default" is gone after its deprecation in 0.7.

    # 3. Normalize duplicated vector_io providers in the baseline.
    dedupe_providers_vector_io(ogx_config)

    # 4. High-level inference providers (Decision S5 — a root-level section).
    inference = lcs_config.get("inference") or {}
    if inference.get("providers"):
        apply_high_level_inference(ogx_config, inference)

    # 5. Ensure MCP tool_runtime for default/profile baselines (skipped for
    #    baseline: empty so migrate round-trips stay lossless).
    if not baseline_was_empty:
        ensure_mcp_tool_runtime(ogx_config)

    # 6. Raw escape hatch, deep-merged with list replacement. It wins over the
    #    baseline and the high-level expansion (R5) but deliberately NOT over
    #    enrichment (step 7).
    if unified and unified.get("native_override"):
        ogx_config = deep_merge_list_replace(ogx_config, unified["native_override"])

    # 7. Existing enrichment — same calls as legacy generate_configuration so
    #    unified output matches legacy output for equivalent inputs (R7).
    #    Applied AFTER the native_override merge (LCORE-3370): in legacy mode
    #    enrichment always post-processes the operator's final run.yaml, so a
    #    migrated config (whose native_override IS the lifted run.yaml) must
    #    get the same treatment or list-shaped enrichment artifacts
    #    (vector_io providers, registered models, azure model_validation) are
    #    replaced wholesale by the lifted lists and silently lost.
    enrich_azure_entra_id_inference(ogx_config, lcs_config.get("azure_entra_id"))
    rag_section = lcs_config.get("rag", {})
    byok_stores = rag_section.get("byok", {}).get("stores", [])
    enrich_byok_rag(ogx_config, byok_stores)
    retrieval = rag_section.get("retrieval", {})
    rag_config_for_solr = {
        "inline": retrieval.get("inline", {}).get("sources", []),
        "tool": retrieval.get("tool", {}).get("sources", []),
    }
    okp_config = rag_section.get("okp", {})
    enrich_solr(ogx_config, rag_config_for_solr, okp_config)
    enrich_vector_store(ogx_config, lcs_config.get("vector_store"))

    # 8. A configuration that relied on the OpenAI row the baseline shipped
    #    through 0.7 now synthesizes without any LLM provider; say so instead
    #    of starting a service that cannot answer (LCORE-3721).
    if loaded_shipped_baseline and not _llm_inference_entries(ogx_config):
        logger.warning(
            "No LLM inference provider is configured: the built-in OpenAI "
            "provider of ogx.config.baseline 'default' was removed in 0.8. "
            "Declare your providers under inference.providers: "
            "https://lightspeed-core.github.io/lightspeed-stack/migrations"
            "/v0.8.0.html#built-in-openai-provider-removed"
        )

    # 9. Dedupe again in case native_override or enrichment reintroduced dupes.
    dedupe_providers_vector_io(ogx_config)

    return ogx_config


def synthesize_to_file(
    lcs_config: dict[str, Any],
    output_file: str,
    config_file_dir: Optional[str] = None,
    default_baseline: Optional[dict[str, Any]] = None,
) -> None:
    """Synthesize a unified config and write it to ``output_file`` with mode 0600.

    The synthesized ``run.yaml`` may carry literal secrets when an operator put
    them into ``native_override`` (or migrated a legacy file), so the file is
    created owner-read/write-only and re-chmodded on every boot rather than
    relying on umask (R10). Parent directories are created as needed.

    Parameters:
        lcs_config: The full ``lightspeed-stack.yaml`` parsed into a dict.
        output_file: Destination path for the synthesized ``run.yaml``.
        config_file_dir: Directory of the loaded ``lightspeed-stack.yaml`` for
            relative ``profile:`` resolution (R8).
        default_baseline: Optional pre-loaded baseline dict.

    Returns:
        None.

    """
    ogx_config = synthesize_configuration(lcs_config, config_file_dir, default_baseline)

    path = Path(output_file)
    if path.parent != Path(""):
        path.parent.mkdir(parents=True, exist_ok=True)

    # O_CREAT's mode only applies when the file is newly created; chmod after
    # the write guarantees 0600 even when overwriting a pre-existing file.
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        yaml.dump(ogx_config, file, Dumper=YamlDumper, default_flow_style=False)
    os.chmod(str(path), 0o600)

    logger.info("Wrote synthesized OGX configuration to %s (mode 0600)", path)


# =============================================================================
# Migration: legacy two-file config -> unified single file (LCORE-2337)
# =============================================================================


def migrate_legacy_config_dict(
    lcs_config: dict[str, Any], run_yaml: dict[str, Any]
) -> dict[str, Any]:
    """Return the unified form of a legacy two-file configuration, as dicts.

    The lift-and-shift of ``migrate_config_dumb`` without the files: the
    ``ogx`` section (or its deprecated ``llama_stack`` alias) loses
    ``library_client_config_path`` and gains a ``config`` block that lifts
    the whole ``run_yaml`` into ``native_override`` over an empty baseline;
    everything else is kept. A ``config_format_version: legacy`` marker
    becomes ``unified`` to agree with the new body.

    Parameters:
        lcs_config: Parsed lightspeed-stack.yaml. Not modified.
        run_yaml: Parsed external run.yaml the legacy path named.

    Returns:
        A new dict holding the unified configuration.

    """
    migrated = dict(lcs_config)
    ogx_section = dict(ogx_config_section(migrated))
    ogx_section.pop("library_client_config_path", None)
    ogx_section["config"] = {
        "baseline": "empty",
        "native_override": run_yaml,
    }
    migrated.pop("llama_stack", None)
    migrated["ogx"] = ogx_section
    if migrated.get("config_format_version") == "legacy":
        migrated["config_format_version"] = "unified"
    return migrated


def legacy_run_yaml_path(lcs_config: dict[str, Any]) -> Optional[str]:
    """Return the external run.yaml path of a legacy two-file configuration.

    A configuration is legacy when its OGX section names
    ``library_client_config_path`` and the file carries no unified synthesis
    input; one that mixes the two is not converted and is left to the
    configuration model, which rejects the mix.

    Parameters:
        lcs_config: Parsed lightspeed-stack.yaml.

    Returns:
        The path as written in the file, or None when the configuration is
        not a legacy two-file one.

    """
    if not isinstance(lcs_config, dict):
        return None
    # A canonical ``ogx`` section that is present but not a mapping is left to
    # the configuration model, which reports it; the ``llama_stack`` alias is
    # read only when ``ogx`` is absent, as the model itself does.
    if lcs_config.get("ogx") is not None and not isinstance(lcs_config["ogx"], dict):
        return None
    path = ogx_config_section(lcs_config).get("library_client_config_path")
    if not isinstance(path, str) or not path or has_synthesis_input(lcs_config):
        return None
    return path


MIGRATE_COMMAND: Final[str] = (
    "lightspeed-stack --migrate-config --run-yaml {run_yaml} -c {config} "
    "--migrate-output lightspeed-stack-unified.yaml"
)


def _resolved_run_yaml_path(lcs_config: dict[str, Any]) -> Optional[str]:
    """Return the legacy run.yaml path with its ``${env.*}`` references resolved.

    Parameters:
        lcs_config: Parsed lightspeed-stack.yaml.

    Returns:
        The resolved path, or None when the configuration is not a legacy
        two-file one.

    Raises:
        EnvVarError: The path references an environment variable that is
            not set.

    """
    raw_path = legacy_run_yaml_path(lcs_config)
    if raw_path is None:
        return None
    return str(replace_env_vars(raw_path))


def convert_legacy_config(
    lcs_config: dict[str, Any], config_file: str
) -> Optional[dict[str, Any]]:
    """Convert a legacy two-file configuration in memory, without logging.

    0.8 removed ``ogx.library_client_config_path`` from the configuration
    model (LCORE-3695). A deployment that still carries it is not refused:
    its configuration is converted the way ``--migrate-config`` converts it
    on disk, and the service runs as it did on 0.7. The compatibility lasts
    until OGX is removed from Lightspeed Core, 1.0 at the latest; from then
    on the field is refused.

    The path may carry ``${env.*}`` references, as it could on 0.7; they are
    resolved before the file is opened. The run.yaml itself is lifted raw,
    so OGX still receives its environment references.

    Parameters:
        lcs_config: Parsed lightspeed-stack.yaml, before environment
            variables are resolved, so the lifted run.yaml stays raw.
        config_file: Path of the loaded file, for the error message.

    Returns:
        The unified configuration dict, or None when the file is not a
        legacy two-file configuration (a file that mixes the legacy path
        with a unified synthesis input counts as not legacy and is left to
        the configuration model, which rejects the mix).

    Raises:
        InvalidConfigurationError: The run.yaml cannot be read or does not
            parse to a mapping; the message names the migration command.
        EnvVarError: The path references an environment variable that is
            not set.

    """
    run_yaml_path = _resolved_run_yaml_path(lcs_config)
    if run_yaml_path is None:
        return None
    command = MIGRATE_COMMAND.format(run_yaml=run_yaml_path, config=config_file)
    try:
        with open(run_yaml_path, encoding="utf-8") as file:
            run_yaml = yaml.safe_load(file)
    except OSError as e:
        raise InvalidConfigurationError(
            f"{config_file} uses the legacy two-file configuration, but its "
            f"run.yaml {run_yaml_path} cannot be read ({e.strerror}). Convert "
            f"the configuration with: {command}"
        ) from e
    except yaml.YAMLError as e:
        # The parser's message can quote the offending lines; a run.yaml may
        # hold literal secrets, so only the position is passed on.
        mark = getattr(e, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark is not None else ""
        raise InvalidConfigurationError(
            f"{config_file} uses the legacy two-file configuration, but its "
            f"run.yaml {run_yaml_path} is not valid YAML{where}. Convert the "
            f"configuration with: {command}"
        ) from e
    if not isinstance(run_yaml, dict):
        raise InvalidConfigurationError(
            f"{config_file} uses the legacy two-file configuration, but "
            f"{run_yaml_path} does not parse to a mapping. Convert the "
            f"configuration with: {command}"
        )
    return migrate_legacy_config_dict(lcs_config, run_yaml)


def convert_legacy_config_at_load(
    lcs_config: dict[str, Any], config_file: str
) -> dict[str, Any]:
    """Convert a legacy two-file configuration when it is loaded, with one ERROR line.

    The loader's entry point around :func:`convert_legacy_config`: a file
    still on the two-file form is converted and one ERROR line names the
    command that makes the conversion permanent. The library client's
    synthesis converts silently through :func:`convert_legacy_config`, so a
    start logs the line once per configuration load.

    Parameters:
        lcs_config: Parsed lightspeed-stack.yaml, before environment
            variables are resolved.
        config_file: Path of the loaded file, for the log line.

    Returns:
        The unified configuration dict, or ``lcs_config`` itself when there
        is nothing to convert.

    Raises:
        InvalidConfigurationError: The run.yaml cannot be read or does not
            parse to a mapping.

    """
    converted = convert_legacy_config(lcs_config, config_file)
    if converted is None:
        return lcs_config
    run_yaml_path = _resolved_run_yaml_path(lcs_config)
    command = MIGRATE_COMMAND.format(run_yaml=run_yaml_path, config=config_file)
    logger.error(
        "%s uses the legacy two-file configuration (library_client_config_path "
        "-> %s), which 0.8 no longer accepts. It was converted in memory for "
        "this start and the service runs as before. Make the conversion "
        "permanent: %s , then start from lightspeed-stack-unified.yaml. This "
        "compatibility ends when OGX is removed from Lightspeed Core, 1.0 at "
        "the latest. See https://lightspeed-core.github.io/lightspeed-stack"
        "/migrations/v0.8.0.html#two-file-configuration-converted-at-start-removed-with-ogx",
        config_file,
        run_yaml_path,
        command,
    )
    return converted


# OGX inference provider_type -> the high-level ``inference.providers`` type
# the 0.8 provider registry serves. OGX types without a registry provider
# (remote::ollama, inline::meta-reference, ...) have no entry and are skipped
# by the derivation with a warning.
OGX_TO_INFERENCE_TYPE: Final[dict[str, str]] = {
    "remote::openai": "openai",
    "remote::azure": "azure",
    "remote::vertexai": "vertexai",
    "remote::bedrock": "bedrock",
    "remote::vllm": "vllm",
    "remote::watsonx": "watsonx",
    "inline::sentence-transformers": "sentence_transformers",
}

# Per high-level type: OGX provider config key -> high-level ``config`` field.
# Keys not listed are carried under ``extra`` so nothing the operator wrote is
# lost; ``allowed_models`` is handled separately.
INFERENCE_CONFIG_KEYS: Final[dict[str, dict[str, str]]] = {
    "openai": {"api_key": "api_key", "base_url": "base_url", "url": "base_url"},
    "azure": {
        "api_key": "api_key",  # nosec B105 - a config key name, not a secret
        "api_base": "base_url",
        "base_url": "base_url",
        "api_version": "api_version",
    },
    "vertexai": {"project": "project", "location": "location"},
    "bedrock": {
        "region_name": "region",
        "region": "region",
        "profile_name": "profile_name",
        "api_key": "api_key",  # nosec B105 - a config key name, not a secret
    },
    "vllm": {
        "api_token": "api_key",  # nosec B105 - a config key name, not a secret
        "api_key": "api_key",  # nosec B105 - a config key name, not a secret
        "url": "base_url",
        "base_url": "base_url",
    },
    "watsonx": {
        "api_key": "api_key",  # nosec B105 - a config key name, not a secret
        "project_id": "project_id",
        "url": "base_url",
        "base_url": "base_url",
    },
    "sentence_transformers": {"device": "device", "cache_dir": "cache_dir"},
}

_MODEL_TYPES: Final[frozenset[str]] = frozenset({"llm", "embedding", "rerank"})
_CONDITIONAL_ID = re.compile(
    r"^\$\{env\.(?P<var>[A-Za-z_][A-Za-z0-9_]*):\+(?P<id>[a-z0-9_-]+)\}$"
)
_PROVIDER_ID = re.compile(r"^[a-z0-9_-]+$")


def _dict_items(value: Any) -> list[dict[str, Any]]:
    """Return the mapping items of a list, or an empty list for anything else."""
    return (
        [item for item in value if isinstance(item, dict)]
        if isinstance(value, list)
        else []
    )


def _source_inference_providers(
    source: dict[str, Any],
) -> Optional[list[dict[str, Any]]]:
    """Return a source's ``providers.inference`` list, or None when it does not define one."""
    providers = source.get("providers")
    if isinstance(providers, dict) and "inference" in providers:
        return _dict_items(providers["inference"])
    return None


def _source_models(source: dict[str, Any]) -> Optional[list[dict[str, Any]]]:
    """Return a source's registered models, or None when it does not define them.

    OGX v2 keeps them under ``registered_resources.models``; older files use
    a top-level ``models`` list.
    """
    registered = source.get("registered_resources")
    if isinstance(registered, dict) and "models" in registered:
        return _dict_items(registered["models"])
    if "models" in source:
        return _dict_items(source["models"])
    return None


def ogx_inference_sources(
    lcs_config: dict[str, Any], config_file_dir: Optional[str] = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return the OGX inference providers and registered models a configuration brings.

    Providers and models are resolved independently, with the replacement
    semantics synthesis applies to lists: a list that ``native_override``
    defines wins, even an empty one, otherwise the profile's list is used,
    otherwise there is none; the shipped baseline carries no LLM provider
    since 0.8. Models are read from ``registered_resources.models`` (OGX v2)
    or the older top-level ``models`` list.

    Parameters:
        lcs_config: Parsed lightspeed-stack.yaml.
        config_file_dir: Directory of the file, for a relative ``profile``.

    Returns:
        The ``providers.inference`` list and the models list, both possibly
        empty.

    """
    unified = ogx_config_section(lcs_config).get("config")
    if not isinstance(unified, dict):
        return [], []
    sources: list[dict[str, Any]] = []
    override = unified.get("native_override")
    if isinstance(override, dict):
        sources.append(override)
    profile = unified.get("profile")
    if profile:
        try:
            with open(
                _resolve_profile_path(profile, config_file_dir), encoding="utf-8"
            ) as file:
                loaded = yaml.safe_load(file)
        except (OSError, yaml.YAMLError):
            loaded = None
        if isinstance(loaded, dict):
            sources.append(loaded)
    providers = next(
        (p for p in map(_source_inference_providers, sources) if p is not None), []
    )
    models = next((m for m in map(_source_models, sources) if m is not None), [])
    return providers, models


def _inference_provider_id(raw: Any) -> Optional[str]:
    """Return a usable high-level provider id for an OGX provider_id, or None.

    The ``${env.VAR:+id}`` idiom gates a provider on an environment variable:
    OGX drops the provider when the variable is unset, so the derivation does
    the same and returns None; when it is set the fixed id is returned.
    """
    if not isinstance(raw, str):
        return None
    conditional = _CONDITIONAL_ID.match(raw)
    if conditional:
        return (
            conditional.group("id")
            if os.environ.get(conditional.group("var"))
            else None
        )
    return raw if _PROVIDER_ID.match(raw) else None


def _resolved(value: Any) -> Optional[str]:
    """Return a model identifier with its ``${env.*}`` references resolved.

    None when the value is not a string, or names a variable that is unset
    and has no default: it identifies nothing until the variable is set.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        resolved = replace_env_vars(value)
    except EnvVarError:
        return None
    return resolved if isinstance(resolved, str) and resolved else None


def _resolved_names(names: list[Any]) -> set[str]:
    """Return the entries of an OGX allow-list with ``${env.*}`` references resolved.

    An entry whose variable is unset and has no default is left out: it names
    nothing until the variable is set.
    """
    return {name for name in map(_resolved, names) if name}


def _derive_allowed_models(
    provider_id: str, ogx_models: list[dict[str, Any]], ogx_allowed: Any
) -> list[dict[str, Any]]:
    """Build ``allowed_models`` entries for one provider from the OGX model list.

    Registered models for the provider become entries; when the OGX provider
    also lists ``allowed_models``, that list narrows them (a registered model
    is kept when its name or backend id is listed), and when nothing is
    registered the list itself becomes the entries.
    """
    allowed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for model in ogx_models:
        if model.get("provider_id") != provider_id:
            continue
        name = model.get("model_id")
        if not isinstance(name, str) or not name or name in seen:
            continue
        seen.add(name)
        entry: dict[str, Any] = {
            "name": name,
            "provider_model_id": model.get("provider_model_id") or name,
        }
        if model.get("model_type") in _MODEL_TYPES:
            entry["model_type"] = model["model_type"]
        metadata = model.get("metadata")
        window = metadata.get("context_window") if isinstance(metadata, dict) else None
        if isinstance(window, int) and not isinstance(window, bool) and window > 0:
            entry["metadata"] = {"context_window": window}
        allowed.append(entry)
    if not isinstance(ogx_allowed, list):
        return allowed
    names = _resolved_names(ogx_allowed)
    if not names:
        return allowed
    from_list = [{"name": name, "provider_model_id": name} for name in sorted(names)]
    if not allowed:
        return from_list
    # The OGX provider's allowed_models narrows what the registered models may
    # offer: a registered model stays when its name or backend id is listed,
    # both sides compared after ${env.*} resolution, as OGX compares them (the
    # entry itself keeps the references as written). A list that matches
    # nothing registered is still the restriction, so the list itself becomes
    # the catalog, as when nothing is registered.
    narrowed = [
        entry
        for entry in allowed
        if _resolved(entry["name"]) in names
        or _resolved(entry["provider_model_id"]) in names
    ]
    return narrowed or from_list


def _derive_one_provider(
    provider: dict[str, Any], ogx_models: list[dict[str, Any]]
) -> Optional[dict[str, Any]]:
    """Derive one ``inference.providers`` entry from one OGX inference provider.

    Parameters:
        provider: One ``providers.inference`` entry of the OGX configuration.
        ogx_models: The models the same source registers.

    Returns:
        The derived entry, or None when the provider has no registry
        equivalent, an unusable id, or is an embedding provider with neither
        registered models nor an allow-list (the entry would be invalid).

    """
    ogx_type = provider.get("provider_type")
    hl_type = OGX_TO_INFERENCE_TYPE.get(ogx_type) if isinstance(ogx_type, str) else None
    provider_id = _inference_provider_id(provider.get("provider_id"))
    if hl_type is None or provider_id is None:
        return None
    raw_config: dict[str, Any] = (
        provider["config"] if isinstance(provider.get("config"), dict) else {}
    )
    config: dict[str, Any] = {}
    extra: dict[str, Any] = {}
    for key, value in raw_config.items():
        if value is None or key == "allowed_models":
            continue
        field = INFERENCE_CONFIG_KEYS[hl_type].get(key)
        if field is not None:
            config.setdefault(field, value)
        else:
            # Synthesis forwards extra to the OGX provider config when the
            # list is adopted, so every unmapped key is kept; the model
            # redacts secret-looking values wherever it is printed.
            extra[key] = value
    allowed = _derive_allowed_models(
        provider_id, ogx_models, raw_config.get("allowed_models")
    )
    if hl_type in EMBEDDING_PROVIDER_TYPES and not allowed:
        return None
    entry: dict[str, Any] = {"type": hl_type, "id": provider_id}
    if config:
        entry["config"] = config
    if extra:
        entry["extra"] = extra
    if allowed:
        entry["allowed_models"] = allowed
        entry["skip_model_discovery"] = True
    return entry


def derive_inference_providers(
    lcs_config: dict[str, Any], config_file_dir: Optional[str] = None
) -> list[dict[str, Any]]:
    """Derive ``inference.providers`` from the OGX inference providers of a configuration.

    Since 0.8 the service serves inference through the providers declared
    under ``inference.providers``; the inference providers of a
    ``native_override`` or profile reach OGX but not the service. A
    configuration that declares none gets them derived here, so a
    lift-and-shift migrated file and a converted two-file one keep working
    until OGX is removed from Lightspeed Core. A declared
    ``inference.providers`` list always wins untouched.

    Each OGX provider with a registry equivalent (see
    :data:`OGX_TO_INFERENCE_TYPE`) becomes one entry: the OGX ``provider_id``
    is the ``id``, the config keys are mapped through
    :data:`INFERENCE_CONFIG_KEYS` and the rest kept under ``extra``, and the
    models the source registers for the provider become ``allowed_models``
    with discovery off, narrowed by the provider's own OGX ``allowed_models``
    when it has one, so the catalog is static as it was on 0.7 and starts
    without reaching the backend. A provider with only the OGX list gets it
    as the static allow-list; one with neither keeps discovery on, as OGX
    did; an embedding provider with neither is skipped, since its entry
    requires an allow-list. Secrets stay as the ``${env.*}``
    references the operator wrote; the loader resolves them with the rest of
    the file. Providers that cannot be derived are reported with a warning.

    Parameters:
        lcs_config: Parsed lightspeed-stack.yaml, before environment
            variables are resolved.
        config_file_dir: Directory of the file, for a relative ``profile``.

    Returns:
        The derived entries, or an empty list when the configuration
        declares providers itself or brings none.

    """
    inference = lcs_config.get("inference")
    if inference is not None and not isinstance(inference, dict):
        return []  # left to the configuration model, which reports it
    if isinstance(inference, dict) and "providers" in inference:
        return []  # declared, even as an empty list: the operator's choice
    ogx_providers, ogx_models = ogx_inference_sources(lcs_config, config_file_dir)
    derived: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for provider in ogx_providers:
        entry = _derive_one_provider(provider, ogx_models)
        if entry is None or entry["id"] in seen_ids:
            logger.warning(
                "OGX inference provider %r (%s) is not derived into "
                "inference.providers (no registry equivalent, no usable id, gated "
                "off by an unset variable, a duplicate id, or an embedding provider "
                "without an allow-list); OGX still uses it, the service's model "
                "catalog does not",
                provider.get("provider_id"),
                provider.get("provider_type"),
            )
            continue
        seen_ids.add(entry["id"])
        derived.append(entry)
    return derived


INFERENCE_PROVIDERS_DOC: Final[str] = (
    "https://lightspeed-core.github.io/lightspeed-stack/migrations/v0.8.0.html"
    "#inference-providers-derived-at-start-declare-them-for-good"
)


def inference_providers_snippet(derived: list[dict[str, Any]]) -> str:
    """Return the ``providers`` list an operator adds under ``inference`` for ``derived``.

    The list goes under the file's existing ``inference`` section, so the
    snippet does not repeat that key. Literal secrets are shown redacted;
    the operator puts the ``${env.*}`` reference they use in their place.
    """
    return yaml.safe_dump(
        {"providers": redact_secrets(derived)},
        sort_keys=False,
        default_flow_style=False,
    ).rstrip()


def derive_inference_providers_at_load(
    lcs_config: dict[str, Any], config_file: str
) -> dict[str, Any]:
    """Add derived ``inference.providers`` to a configuration that declares none.

    The loader's entry point around :func:`derive_inference_providers`: when
    something is derived, the returned copy carries it and one ERROR line
    prints the block to declare, so the operator can paste it and the
    derivation stops. The compatibility ends when OGX is removed from
    Lightspeed Core, 1.0 at the latest.

    Parameters:
        lcs_config: Parsed lightspeed-stack.yaml, before environment
            variables are resolved.
        config_file: Path of the loaded file, for the log line and a
            relative ``profile``.

    Returns:
        A copy with the derived providers, or ``lcs_config`` itself when
        nothing is derived.

    """
    derived = derive_inference_providers(
        lcs_config, os.path.dirname(os.path.abspath(config_file))
    )
    if not derived:
        return lcs_config
    result = copy.deepcopy(lcs_config)
    inference = result.get("inference")
    if not isinstance(inference, dict):
        inference = {}
        result["inference"] = inference
    inference["providers"] = derived
    logger.error(
        "%s declares no inference.providers; since 0.8 the service serves "
        "inference through them, not through the OGX providers of "
        "native_override or a profile. %d provider(s) were derived from the OGX "
        "configuration for this start. Declare them for good by adding this "
        "providers list under the file's inference section (create the "
        "section if there is none; a ********** stands for a literal value "
        "under a secret-looking key, put the ${env.*} reference you use, or the "
        "plain value if it is no secret, in its place; the list is a snapshot "
        "of this environment, declare any provider or model an unset variable "
        "left out; an inference list under native_override replaces the whole "
        "OGX one, so keep it complete for what OGX still needs, such as an "
        "embedding provider a vector store uses, or remove it entirely once the "
        "baseline, a profile or the declared list supplies them):\n%s\nThis "
        "compatibility ends when OGX "
        "is removed from Lightspeed Core, 1.0 at the latest. See %s",
        config_file,
        len(derived),
        inference_providers_snippet(derived),
        INFERENCE_PROVIDERS_DOC,
    )
    return result


def migrate_config_dumb(
    run_yaml_path: str,
    lightspeed_yaml_path: str,
    output_path: str,
) -> None:
    """Migrate a legacy two-file config to a unified single file (dumb mode).

    "Dumb" lift-and-shift: the operator's ``lightspeed-stack.yaml`` is kept
    verbatim except for its ``ogx`` section, where
    ``library_client_config_path`` is dropped and replaced by a unified
    ``config`` block that lifts the *entire* legacy ``run.yaml`` body into
    ``native_override`` with ``baseline: empty``. Synthesizing the result then
    starts from an empty baseline and deep-merges only the lifted run.yaml, so
    it reproduces the original run.yaml (Decision T7) — a lossless round-trip,
    without trying to factor anything into high-level sections (that "smart"
    mode is deferred future work).

    All other ``lightspeed-stack.yaml`` content (name, service, byok_rag, …) is
    preserved untouched, so any existing enrichment keeps working in unified
    mode exactly as it did in legacy mode.

    When the lifted ``run.yaml`` has inference providers the service can
    derive, the ``inference.providers`` list it would derive at start is
    appended as a comment block for the operator to adopt; the YAML body
    itself is unchanged.

    Parameters:
        run_yaml_path: Path to the legacy OGX ``run.yaml``.
        lightspeed_yaml_path: Path to the legacy ``lightspeed-stack.yaml``.
        output_path: Path to write the unified ``lightspeed-stack.yaml``.

    Returns:
        None.

    Raises:
        OSError: If an input file cannot be read or the output cannot be
            written.
        yaml.YAMLError: If an input file is not valid YAML.
        ValueError: If either input file does not parse to a mapping (e.g. an
            empty or comment-only file).

    """
    with open(run_yaml_path, encoding="utf-8") as file:
        run_yaml = yaml.safe_load(file)
    with open(lightspeed_yaml_path, encoding="utf-8") as file:
        lcs_config = yaml.safe_load(file)

    # An empty or comment-only YAML file parses to None; fail with a clear
    # message rather than a downstream AttributeError/TypeError.
    if not isinstance(lcs_config, dict):
        raise ValueError(
            f"{lightspeed_yaml_path} did not parse to a mapping; cannot migrate."
        )
    if not isinstance(run_yaml, dict):
        raise ValueError(f"{run_yaml_path} did not parse to a mapping; cannot migrate.")

    lcs_config = migrate_legacy_config_dict(lcs_config, run_yaml)

    logger.info(
        "Migrating legacy config (%s + %s) to unified %s",
        lightspeed_yaml_path,
        run_yaml_path,
        output_path,
    )
    # The lifted run.yaml may carry literal secrets, so write owner-only (0600),
    # matching synthesize_to_file. O_CREAT's mode only applies on create, so
    # chmod after the write also tightens a pre-existing file.
    fd = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        yaml.dump(lcs_config, file, Dumper=YamlDumper, default_flow_style=False)
        # Since 0.8 the service serves inference through inference.providers.
        # The migrated file declares none, so the service derives them at
        # every start (with an ERROR line) until OGX is removed; the block it
        # derives is written here as a comment for the operator to adopt.
        derived = derive_inference_providers(
            lcs_config, os.path.dirname(os.path.abspath(lightspeed_yaml_path))
        )
        if derived:
            file.write(
                "\n# Since 0.8 the service serves inference through "
                "inference.providers, which this\n# file does not declare: "
                "they are derived from native_override at every start, with "
                "an\n# ERROR line, until OGX is removed. Declare them for good: "
                "add this providers list\n# under the inference section above "
                "(create the section if there is none), replacing\n# any "
                "********** (a literal value under a secret-looking key) with "
                "the ${env.*}\n# reference you use, or the plain value if it "
                "is no secret. The list is a snapshot of\n# this environment: "
                "declare any provider or model an unset variable left out. "
                "An\n# inference list under native_override replaces the "
                "whole OGX one, so keep it\n# complete for what OGX still "
                "needs (such as an embedding provider a vector store\n# uses) "
                "or remove it entirely once the baseline, a profile or the "
                "declared list\n# supplies them.\n"
            )
            for line in inference_providers_snippet(derived).splitlines():
                file.write(f"# {line}\n" if line else "#\n")
            logger.info(
                "Wrote %d derived inference.providers entries as a comment block "
                "to adopt; the service derives them at start until then",
                len(derived),
            )
    os.chmod(output_path, 0o600)


# =============================================================================
# Main Generation Function (service/container mode only)
# =============================================================================


def generate_configuration(
    input_file: str,
    output_file: str,
    config: dict[str, Any],
) -> None:
    """Generate enriched OGX configuration for service/container mode.

    Args:
        input_file: Path to input OGX config
        output_file: Path to write enriched config
        config: Lightspeed config dict (from YAML)

    """
    logger.info("Reading OGX configuration from file %s", input_file)

    with open(input_file, encoding="utf-8") as file:
        ogx_config = yaml.safe_load(file)

    dedupe_providers_vector_io(ogx_config)

    # Enrichment: Azure Entra ID deferred auth
    enrich_azure_entra_id_inference(ogx_config, config.get("azure_entra_id"))

    # Enrichment: BYOK RAG
    rag_section = config.get("rag", {})
    byok_stores = rag_section.get("byok", {}).get("stores", [])
    enrich_byok_rag(ogx_config, byok_stores)

    # Enrichment: Solr - enabled when "okp" appears in either inline or tool list
    retrieval = rag_section.get("retrieval", {})
    rag_config_for_solr = {
        "inline": retrieval.get("inline", {}).get("sources", []),
        "tool": retrieval.get("tool", {}).get("sources", []),
    }
    okp_config = rag_section.get("okp", {})
    enrich_solr(ogx_config, rag_config_for_solr, okp_config)

    dedupe_providers_vector_io(ogx_config)

    logger.info("Writing OGX configuration into file %s", output_file)

    with open(output_file, "w", encoding="utf-8") as file:
        yaml.dump(ogx_config, file, Dumper=YamlDumper, default_flow_style=False)


# =============================================================================
# CLI Entry Point
# =============================================================================


def has_synthesis_input(lcs_config: dict[str, Any]) -> bool:
    """Return True when a raw lightspeed config carries a synthesis input.

    Mirrors the unified-vs-legacy detection of the root ``Configuration``
    model (``check_unified_vs_legacy``) for callers that work with the raw
    YAML dict, such as the CLI: a non-empty top-level ``inference.providers``,
    a non-empty ``vector_store.providers``, or an ``ogx.config`` block
    signal unified mode (R11).

    Parameters:
        lcs_config: The ``lightspeed-stack.yaml`` contents parsed into a dict.

    Returns:
        bool: True when any synthesis input is present.

    """
    inference = lcs_config.get("inference")
    vector_store = lcs_config.get("vector_store")
    ogx_section = ogx_config_section(lcs_config)
    # A section that is not a mapping is left to the configuration model,
    # which reports it; it is no synthesis input.
    return (
        (isinstance(inference, dict) and bool(inference.get("providers")))
        or (isinstance(vector_store, dict) and bool(vector_store.get("providers")))
        or ogx_section.get("config") is not None
    )


def main() -> None:
    """CLI entry point with unified-vs-legacy auto-detection.

    Auto-detects the configuration shape from the ``--config`` file (spec
    "Trigger mechanism"): when it carries a synthesis input the full run.yaml
    is synthesized from it and ``--input`` is ignored, so no external
    run.yaml needs to exist; otherwise the legacy path enriches the
    ``--input`` run.yaml in place. Server-mode container entrypoints rely on
    this dispatch to serve both modes with a single invocation.

    Configures logging first so the INFO lines this module emits reach the
    container log: run as a bare script there is no handler on the root
    logger, and ``logging.lastResort`` would drop everything below WARNING.
    """
    parser = ArgumentParser(
        description="Enrich or synthesize OGX config from Lightspeed values",
    )
    parser.add_argument(
        "-c",
        "--config",
        default="lightspeed-stack.yaml",
        help="Lightspeed config file (default: lightspeed-stack.yaml)",
    )
    parser.add_argument(
        "-i",
        "--input",
        default=None,
        help="Input OGX config for legacy enrichment mode "
        "(default: run.yaml); not valid with --synthesize",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="run_.yaml",
        help="Output config file (default: run_.yaml)",
    )
    parser.add_argument(
        "--synthesize",
        action="store_true",
        help="Build a complete run.yaml from -c alone instead of enriching "
        "an existing run.yaml given by -i",
    )
    args = parser.parse_args()

    # Configure logging before doing any work. This module runs as a bare
    # script from the container entrypoint (scripts/ogx-entrypoint.sh), so
    # nothing has installed a handler on the root logger; Python's lastResort
    # then emits WARNING and above only, and every INFO line this module
    # writes -- including which config shape was detected and where the
    # synthesized run.yaml was written -- is silently dropped. AsyncOgxClient
    # already does this for the in-process path, for the same reason.
    setup_logging()

    if args.synthesize and args.input is not None:
        parser.error(
            "-i/--input is not valid with --synthesize; synthesize builds "
            "the config from -c alone"
        )

    # An empty or comment-only -c file loads as {} rather than None; this
    # applies to both modes (legacy previously raised on config.get()).
    with open(args.config, encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}

    if args.synthesize or has_synthesis_input(config):
        config_file_dir = os.path.dirname(os.path.abspath(args.config))
        synthesize_to_file(config, args.output, config_file_dir)
    else:
        generate_configuration(args.input or "run.yaml", args.output, config)


if __name__ == "__main__":
    main()
