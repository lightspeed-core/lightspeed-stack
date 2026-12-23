"""Unit tests for pattern redaction."""

import re

import pytest

from safety.redaction.capability import DEFAULT_REPLACEMENT, RedactionCapability
from safety.types import GuardrailResult


@pytest.mark.asyncio
async def test_patterns_share_one_replacement() -> None:
    """Named patterns are compiled with the shared replacement."""
    capability = RedactionCapability(
        patterns={"digits": r"\d+"},
        replacement="[NUM]",
    )

    result = await capability.evaluate("id 123")

    assert result == GuardrailResult.replace("id [NUM]")
    assert list(capability.type) == ["input", "output"]


@pytest.mark.asyncio
async def test_compiled_rules_keep_their_own_replacements() -> None:
    """Precompiled rules apply each pattern's replacement and flags."""
    capability = RedactionCapability(
        compiled_rules=(
            (re.compile(r"\d+", re.IGNORECASE), "[NUM]"),
            (re.compile("secret"), "[SECRET]"),
        )
    )

    result = await capability.evaluate("Secret 42")

    assert result == GuardrailResult.replace("Secret [NUM]")
    missed = await capability.evaluate("nothing")
    assert missed == GuardrailResult.allow()


@pytest.mark.asyncio
async def test_unset_replacement_uses_the_default() -> None:
    """A missing replacement becomes the module default before matching."""
    capability = RedactionCapability(patterns={"word": "secret"})

    result = await capability.evaluate("secret")

    assert result == GuardrailResult.replace(DEFAULT_REPLACEMENT)
