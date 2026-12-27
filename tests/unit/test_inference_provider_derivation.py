"""Unit tests for deriving ``inference.providers`` from a configuration's OGX providers.

Since 0.8 the service serves inference through ``inference.providers``. A
configuration that declares none, a lift-and-shift migrated file or a
converted two-file one, can have them derived from the inference providers
of its ``native_override`` or profile; these tests cover the derivation
itself. A declared list always wins untouched.
"""

import logging
from pathlib import Path
from typing import Any

import pytest
import yaml

from models.config import OpenAIInferenceProviderEntry
from ogx_configuration import (
    derive_inference_providers,
    ogx_inference_sources,
)

OPENAI = {
    "provider_id": "openai",
    "provider_type": "remote::openai",
    "config": {"api_key": "${env.OPENAI_API_KEY}", "base_url": "https://api.example"},
}
MODELS = [
    {
        "model_id": "gpt-4o-mini",
        "provider_id": "openai",
        "provider_model_id": "gpt-4o-mini",
        "model_type": "llm",
    },
    {"model_id": "gpt-4o", "provider_id": "openai", "provider_model_id": "gpt-4o"},
]


def _unified(
    providers: list[dict[str, Any]],
    models: list[dict[str, Any]] | None = None,
    *,
    v2: bool = False,
    inference: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a lift-and-shift configuration carrying ``providers`` and ``models``."""
    override: dict[str, Any] = {"version": 2, "providers": {"inference": providers}}
    if models is not None:
        if v2:
            override["registered_resources"] = {"models": models}
        else:
            override["models"] = models
    config: dict[str, Any] = {
        "ogx": {
            "use_as_library_client": True,
            "config": {"baseline": "empty", "native_override": override},
        }
    }
    if inference is not None:
        config["inference"] = inference
    return config


def test_openai_provider_with_registered_models_gets_a_static_catalog() -> None:
    """Registered models become allowed_models and discovery is switched off."""
    derived = derive_inference_providers(_unified([OPENAI], MODELS))
    assert derived == [
        {
            "type": "openai",
            "id": "openai",
            "config": {
                "api_key": "${env.OPENAI_API_KEY}",
                "base_url": "https://api.example",
            },
            "allowed_models": [
                {
                    "name": "gpt-4o-mini",
                    "provider_model_id": "gpt-4o-mini",
                    "model_type": "llm",
                },
                {"name": "gpt-4o", "provider_model_id": "gpt-4o"},
            ],
            "skip_model_discovery": True,
        }
    ]


def test_models_are_read_from_registered_resources_too() -> None:
    """The OGX v2 ``registered_resources.models`` list is used like the older ``models``."""
    derived = derive_inference_providers(_unified([OPENAI], MODELS, v2=True))
    assert [m["name"] for m in derived[0]["allowed_models"]] == [
        "gpt-4o-mini",
        "gpt-4o",
    ]


def test_provider_without_registered_models_keeps_discovery() -> None:
    """No models for the provider: no allow-list, discovery stays on as OGX did."""
    derived = derive_inference_providers(_unified([OPENAI]))
    assert derived == [
        {
            "type": "openai",
            "id": "openai",
            "config": {
                "api_key": "${env.OPENAI_API_KEY}",
                "base_url": "https://api.example",
            },
        }
    ]


def test_ogx_allowed_models_list_is_used_when_nothing_is_registered() -> None:
    """A provider-level ``allowed_models`` list of ids becomes the allow-list."""
    provider = {
        "provider_id": "openai",
        "provider_type": "remote::openai",
        "config": {"api_key": "${env.OPENAI_API_KEY}", "allowed_models": ["gpt-4o"]},
    }
    derived = derive_inference_providers(_unified([provider]))
    assert derived[0]["allowed_models"] == [
        {"name": "gpt-4o", "provider_model_id": "gpt-4o"}
    ]
    assert derived[0]["skip_model_discovery"] is True
    assert "allowed_models" not in derived[0]["config"]


@pytest.mark.parametrize(
    ("provider", "expected"),
    [
        (
            {
                "provider_id": "vllm",
                "provider_type": "remote::vllm",
                "config": {
                    "url": "http://vllm:8000/v1",
                    "api_token": "${env.VLLM_API_KEY}",
                    "max_tokens": 4096,
                    "tls_verify": False,
                },
            },
            {
                "type": "vllm",
                "id": "vllm",
                "config": {
                    "base_url": "http://vllm:8000/v1",
                    "api_key": "${env.VLLM_API_KEY}",
                },
                "extra": {"max_tokens": 4096, "tls_verify": False},
            },
        ),
        (
            {
                "provider_id": "google-vertex",
                "provider_type": "remote::vertexai",
                "config": {
                    "project": "${env.VERTEX_AI_PROJECT_ID}",
                    "location": "${env.VERTEX_AI_LOCATION}",
                },
            },
            {
                "type": "vertexai",
                "id": "google-vertex",
                "config": {
                    "project": "${env.VERTEX_AI_PROJECT_ID}",
                    "location": "${env.VERTEX_AI_LOCATION}",
                },
            },
        ),
        (
            {
                "provider_id": "azure",
                "provider_type": "remote::azure",
                "config": {
                    "api_key": "${env.AZURE_API_KEY}",
                    "api_base": "https://x.openai.azure.com",
                    "api_version": "2024-02-01",
                },
            },
            {
                "type": "azure",
                "id": "azure",
                "config": {
                    "api_key": "${env.AZURE_API_KEY}",
                    "base_url": "https://x.openai.azure.com",
                    "api_version": "2024-02-01",
                },
            },
        ),
        (
            {
                "provider_id": "watsonx",
                "provider_type": "remote::watsonx",
                "config": {
                    "url": "https://us-south.ml.cloud.ibm.com",
                    "api_key": "${env.WATSONX_API_KEY}",
                    "project_id": "${env.WATSONX_PROJECT_ID}",
                },
            },
            {
                "type": "watsonx",
                "id": "watsonx",
                "config": {
                    "base_url": "https://us-south.ml.cloud.ibm.com",
                    "api_key": "${env.WATSONX_API_KEY}",
                    "project_id": "${env.WATSONX_PROJECT_ID}",
                },
            },
        ),
        (
            {
                "provider_id": "bedrock",
                "provider_type": "remote::bedrock",
                "config": {"region_name": "us-east-1", "aws_access_key_id": "${env.K}"},
            },
            {
                "type": "bedrock",
                "id": "bedrock",
                "config": {"region": "us-east-1"},
                "extra": {"aws_access_key_id": "${env.K}"},
            },
        ),
    ],
)
def test_each_provider_type_maps_its_config(
    provider: dict[str, Any], expected: dict[str, Any]
) -> None:
    """Known OGX config keys land on the high-level fields, the rest under extra."""
    assert derive_inference_providers(_unified([provider])) == [expected]


def test_unmapped_keys_are_kept_in_extra_and_shown_redacted() -> None:
    """Every unmapped key stays in extra for synthesis; the model prints secrets masked."""
    provider = {
        "provider_id": "openai",
        "provider_type": "remote::openai",
        "config": {
            "api_key": "${env.OPENAI_API_KEY}",
            "organization_token": "literal-token",
            "max_tokens": "${env.MAX_TOKENS:=4096}",
            "timeout": 30,
            "options": {"api_key": "nested-literal", "region": "eu"},
        },
    }
    derived = derive_inference_providers(_unified([provider]))
    assert derived[0]["extra"] == {
        "organization_token": "literal-token",
        "max_tokens": "${env.MAX_TOKENS:=4096}",
        "timeout": 30,
        "options": {"api_key": "nested-literal", "region": "eu"},
    }
    entry = OpenAIInferenceProviderEntry.model_validate(derived[0])
    assert entry.extra is not None
    assert entry.extra["organization_token"] == "literal-token"
    dumped = entry.model_dump()["extra"]
    assert dumped == {
        "organization_token": "**********",
        "max_tokens": "${env.MAX_TOKENS:=4096}",
        "timeout": 30,
        "options": {"api_key": "**********", "region": "eu"},
    }
    assert "literal-token" not in repr(entry)
    assert "nested-literal" not in repr(entry)


def test_a_declared_empty_providers_list_is_kept() -> None:
    """``inference.providers: []`` is the operator's choice and is never replaced."""
    assert not derive_inference_providers(
        _unified([OPENAI], MODELS, inference={"providers": []})
    )


def test_the_providers_allow_list_narrows_the_registered_models() -> None:
    """A registered model the OGX allowed_models list excludes is not offered."""
    provider_config: dict[str, str | list[str]] = {
        "api_key": "${env.OPENAI_API_KEY}",
        "allowed_models": ["gpt-4o"],
    }
    provider = {
        "provider_id": "openai",
        "provider_type": "remote::openai",
        "config": provider_config,
    }
    derived = derive_inference_providers(_unified([provider], MODELS))
    assert [m["name"] for m in derived[0]["allowed_models"]] == ["gpt-4o"]
    # a list that matches nothing registered is still the restriction
    provider_config["allowed_models"] = ["somewhere-else"]
    derived = derive_inference_providers(_unified([provider], MODELS))
    assert [m["name"] for m in derived[0]["allowed_models"]] == ["somewhere-else"]


def test_the_allow_list_is_compared_after_env_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An allow-list entry written as ${env.X:=default} matches the resolved id."""
    provider = {
        "provider_id": "openai",
        "provider_type": "remote::openai",
        "config": {
            "api_key": "${env.OPENAI_API_KEY}",
            "allowed_models": [
                "${env.LCS_TEST_MODEL:=gpt-4o}",
                "${env.LCS_TEST_UNSET_MODEL}",
            ],
        },
    }
    monkeypatch.delenv("LCS_TEST_MODEL", raising=False)
    monkeypatch.delenv("LCS_TEST_UNSET_MODEL", raising=False)
    derived = derive_inference_providers(_unified([provider], MODELS))
    assert [m["name"] for m in derived[0]["allowed_models"]] == ["gpt-4o"]
    monkeypatch.setenv("LCS_TEST_MODEL", "gpt-4o-mini")
    derived = derive_inference_providers(_unified([provider], MODELS))
    assert [m["name"] for m in derived[0]["allowed_models"]] == ["gpt-4o-mini"]


def test_registered_model_ids_are_resolved_before_the_allow_list_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A model_id written as ${env.X:=default} matches an allow-list naming the default."""
    provider = {
        "provider_id": "openai",
        "provider_type": "remote::openai",
        "config": {"api_key": "${env.OPENAI_API_KEY}", "allowed_models": ["gpt-4o"]},
    }
    registered = "${env.LCS_TEST_REGISTERED:=gpt-4o}"
    models = [
        {
            "model_id": registered,
            "provider_id": "openai",
            "provider_model_id": registered,
        },
        MODELS[0],
    ]
    monkeypatch.delenv("LCS_TEST_REGISTERED", raising=False)
    derived = derive_inference_providers(_unified([provider], models))
    # the entry keeps the reference as written; only the comparison resolves it
    assert [m["name"] for m in derived[0]["allowed_models"]] == [registered]
    # resolved to something else, nothing registered matches: the list is the catalog
    monkeypatch.setenv("LCS_TEST_REGISTERED", "gpt-4o-mini")
    derived = derive_inference_providers(_unified([provider], models))
    assert [m["name"] for m in derived[0]["allowed_models"]] == ["gpt-4o"]


def test_embedding_provider_is_derived_only_with_its_models() -> None:
    """sentence-transformers needs an allow-list, so it is derived only when models exist."""
    st = {
        "provider_id": "sentence-transformers",
        "provider_type": "inline::sentence-transformers",
        "config": {},
    }
    assert not derive_inference_providers(_unified([st]))
    embedding = [
        {
            "model_id": "all-mpnet-base-v2",
            "provider_id": "sentence-transformers",
            "provider_model_id": "sentence-transformers/all-mpnet-base-v2",
            "model_type": "embedding",
        }
    ]
    derived = derive_inference_providers(_unified([st], embedding))
    assert derived == [
        {
            "type": "sentence_transformers",
            "id": "sentence-transformers",
            "allowed_models": [
                {
                    "name": "all-mpnet-base-v2",
                    "provider_model_id": "sentence-transformers/all-mpnet-base-v2",
                    "model_type": "embedding",
                }
            ],
            "skip_model_discovery": True,
        }
    ]


def test_conditional_id_follows_its_environment_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``${env.OPENAI_API_KEY:+openai}`` is openai when the variable is set, nothing otherwise."""
    provider = dict(OPENAI, provider_id="${env.OPENAI_API_KEY:+openai}")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-unit")
    derived = derive_inference_providers(_unified([provider]))
    assert derived[0]["id"] == "openai"
    monkeypatch.delenv("OPENAI_API_KEY")
    assert not derive_inference_providers(_unified([provider]))


def test_unsupported_and_duplicate_providers_are_skipped_with_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A type without a registry equivalent, or a repeated id, is reported and left out."""
    ollama = {"provider_id": "ollama", "provider_type": "remote::ollama", "config": {}}
    with caplog.at_level(logging.WARNING, logger="lightspeed_stack.ogx_configuration"):
        derived = derive_inference_providers(_unified([ollama, OPENAI, OPENAI]))
    assert [d["id"] for d in derived] == ["openai"]
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 2
    assert "'ollama'" in warnings[0]


def test_declared_providers_win_untouched() -> None:
    """A configuration with its own inference.providers derives nothing."""
    declared = {"providers": [{"type": "vllm", "config": {"base_url": "http://v"}}]}
    assert not derive_inference_providers(
        _unified([OPENAI], MODELS, inference=declared)
    )


def test_nothing_to_derive_returns_the_same_object() -> None:
    """Remote mode, the shipped baseline and an empty override derive nothing."""
    for config in (
        {"ogx": {"url": "http://localhost:8321"}},
        {"ogx": {"use_as_library_client": True, "config": {"baseline": "default"}}},
        _unified([]),
    ):
        assert not derive_inference_providers(config)
        assert ogx_inference_sources(config) == ([], [])


def test_an_empty_override_list_is_authoritative(tmp_path: Path) -> None:
    """An empty override list of providers wins over the profile's, as in synthesis."""
    (tmp_path / "profile.yaml").write_text(
        yaml.dump({"providers": {"inference": [OPENAI]}, "models": MODELS}),
        encoding="utf-8",
    )
    config = {
        "ogx": {
            "use_as_library_client": True,
            "config": {
                "profile": "profile.yaml",
                "native_override": {"providers": {"inference": []}},
            },
        }
    }
    assert ogx_inference_sources(config, str(tmp_path)) == ([], MODELS)
    assert not derive_inference_providers(config, str(tmp_path))


def test_providers_and_models_are_resolved_independently(tmp_path: Path) -> None:
    """A provider-only override keeps the profile's models; a model-only override replaces them."""
    (tmp_path / "profile.yaml").write_text(
        yaml.dump({"providers": {"inference": [OPENAI]}, "models": MODELS}),
        encoding="utf-8",
    )
    vllm = {
        "provider_id": "openai",
        "provider_type": "remote::openai",
        "config": {"api_key": "${env.OTHER_KEY}"},
    }
    provider_only = {
        "ogx": {
            "use_as_library_client": True,
            "config": {
                "profile": "profile.yaml",
                "native_override": {"providers": {"inference": [vllm]}},
            },
        }
    }
    derived = derive_inference_providers(provider_only, str(tmp_path))
    assert derived[0]["config"] == {"api_key": "${env.OTHER_KEY}"}
    assert [m["name"] for m in derived[0]["allowed_models"]] == [
        "gpt-4o-mini",
        "gpt-4o",
    ]
    model_only = {
        "ogx": {
            "use_as_library_client": True,
            "config": {
                "profile": "profile.yaml",
                "native_override": {"registered_resources": {"models": []}},
            },
        }
    }
    derived = derive_inference_providers(model_only, str(tmp_path))
    assert derived[0]["id"] == "openai"
    assert "allowed_models" not in derived[0]


def test_a_context_window_in_the_model_metadata_is_carried() -> None:
    """A registered model's metadata.context_window reaches the allow-list; junk does not."""
    models = [
        {
            "model_id": "a",
            "provider_id": "openai",
            "metadata": {"context_window": 128000},
        },
        {
            "model_id": "b",
            "provider_id": "openai",
            "metadata": {"context_window": "big"},
        },
        {
            "model_id": "c",
            "provider_id": "openai",
            "metadata": {"context_window": True},
        },
        {
            "model_id": "d",
            "provider_id": "openai",
            "metadata": {"embedding_dimension": 768},
        },
    ]
    derived = derive_inference_providers(_unified([OPENAI], models))
    by_name = {m["name"]: m for m in derived[0]["allowed_models"]}
    assert by_name["a"]["metadata"] == {"context_window": 128000}
    assert "metadata" not in by_name["b"]
    assert "metadata" not in by_name["c"]
    assert "metadata" not in by_name["d"]


def test_profile_is_a_source_when_the_override_brings_no_providers(
    tmp_path: Path,
) -> None:
    """Inference providers of a profile file are derived; a relative profile resolves."""
    (tmp_path / "profile.yaml").write_text(
        yaml.dump({"providers": {"inference": [OPENAI]}, "models": MODELS}),
        encoding="utf-8",
    )
    config = {
        "ogx": {
            "use_as_library_client": True,
            "config": {"profile": "profile.yaml", "native_override": {"server": {}}},
        }
    }
    derived = derive_inference_providers(config, str(tmp_path))
    assert derived[0]["id"] == "openai"
    assert len(derived[0]["allowed_models"]) == 2
