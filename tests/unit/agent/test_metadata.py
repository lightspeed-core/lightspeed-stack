"""Unit tests for agent run metadata helpers."""

from typing import Any, Optional

import pytest
from pydantic_ai import Agent, RunContext
from pydantic_ai.models.test import TestModel

from agent.metadata import build_resolved_model_metadata, get_resolved_model


def test_resolved_model_round_trips() -> None:
    """Ids written by the builder are read back unchanged."""
    metadata = build_resolved_model_metadata("openai", "gpt")

    assert get_resolved_model(metadata) == ("openai", "gpt")


def test_resolved_model_is_namespaced() -> None:
    """Ids live under one namespaced key, leaving top-level keys free."""
    metadata = build_resolved_model_metadata("openai", "gpt")

    assert list(metadata) == ["lightspeed"]


@pytest.mark.parametrize(
    "metadata",
    [
        None,
        {},
        {"provider_id": "openai", "model_id": "gpt"},
        {"lightspeed": "not-a-mapping"},
        {"lightspeed": {"provider_id": "openai"}},
        {"lightspeed": {"model_id": "gpt"}},
    ],
)
def test_missing_resolved_model_returns_none(
    metadata: Optional[dict[str, Any]],
) -> None:
    """Metadata without both namespaced ids yields None instead of raising."""
    assert get_resolved_model(metadata) is None


def test_resolved_model_survives_run_metadata_merge() -> None:
    """Run-level metadata merged over the agent's does not drop the ids."""
    agent = Agent(TestModel(), metadata=build_resolved_model_metadata("openai", "gpt"))

    result = agent.run_sync("hi", metadata={"provider_id": "other"})

    assert get_resolved_model(result.metadata) == ("openai", "gpt")


def test_resolved_model_is_readable_during_the_run() -> None:
    """Tools see the resolved ids through RunContext.metadata."""
    seen: list[tuple[str, str]] = []
    agent = Agent(TestModel(), metadata=build_resolved_model_metadata("openai", "gpt"))

    @agent.tool
    def probe(ctx: RunContext[None]) -> str:
        """Record the resolved ids visible inside the run."""
        seen.append(get_resolved_model(ctx.metadata))
        return "ok"

    agent.run_sync("hi")

    assert seen == [("openai", "gpt")]
