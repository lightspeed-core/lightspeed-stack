"""Unit tests for shield capability construction."""

import logging
from types import SimpleNamespace

import pytest
from pytest_mock import MockerFixture, MockType

from agent.capabilities.shields.factory import ShieldFactory
from agent.types.settings import ShieldSettings
from models.config import (
    GraniteGuardianConfig,
    QuestionValidityConfig,
    RedactionConfig,
    RedactionRule,
    RiskDefinition,
)
from safety.granite_guardian.capability import GraniteGuardian
from safety.question_validity.capability import (
    DEFAULT_INVALID_QUESTION_RESPONSE,
    QuestionValidityCapability,
)
from safety.redaction.capability import RedactionCapability


def _question(
    name: str = "topic", model_id: str = "openai/guard-model"
) -> SimpleNamespace:
    """Build a question-validity shield entry."""
    return SimpleNamespace(
        name=name,
        config=QuestionValidityConfig(model_id=model_id),
    )


def _redaction(name: str = "pii") -> SimpleNamespace:
    """Build a redaction shield entry with two differently replaced rules."""
    return SimpleNamespace(
        name=name,
        config=RedactionConfig(
            rules=[
                RedactionRule(pattern=r"\d+", replacement="[NUM]"),
                RedactionRule(
                    pattern="secret",
                    replacement="[SECRET]",
                    case_sensitive=True,
                ),
            ],
            case_sensitive=False,
        ),
    )


def _guardian(name: str = "guardian") -> SimpleNamespace:
    """Build a Granite Guardian shield entry with one disabled risk."""
    return SimpleNamespace(
        name=name,
        config=GraniteGuardianConfig(
            url="http://guardian.example/v1",
            model_id="vllm/granite-guardian",
            streaming_output_check_interval_tokens=20,
            risks=[
                RiskDefinition(
                    name="harm",
                    description="Harmful content",
                    points=["input"],
                    violation_message="blocked",
                ),
                RiskDefinition(
                    name="ignored",
                    description="Disabled risk",
                    points=["output"],
                    violation_message="nope",
                    enabled=False,
                ),
            ],
        ),
    )


def _install(
    mocker: MockerFixture, shields: list[SimpleNamespace]
) -> dict[str, MockType]:
    """Patch shield configuration and model resolution."""
    mocker.patch(
        "agent.capabilities.shields.factory.configuration",
        SimpleNamespace(shields=shields),
    )
    model = mocker.Mock(name="guard-model")
    guardian_model = mocker.Mock(name="guardian-model")
    resolved = {
        ("llm", "openai", "guard-model"): model,
        ("llm", "vllm", "granite-guardian"): guardian_model,
    }
    registry = mocker.Mock()
    registry.resolve_model_instance.side_effect = lambda *args: resolved[args]
    mocker.patch(
        "agent.capabilities.shields.factory.ProviderRegistry",
        return_value=registry,
    )
    return {"model": model, "registry": registry, "guardian_model": guardian_model}


def test_empty_settings_build_nothing() -> None:
    """No shield settings produce no capabilities."""
    assert ShieldFactory.build_capabilities([]) == []


def test_disabled_shield_is_skipped(
    mocker: MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    """A disabled setting does not look up or warn about the shield."""
    builders = _install(mocker, [])

    with caplog.at_level(logging.WARNING):
        assert (
            ShieldFactory.build_capability(ShieldSettings(id="topic", enabled=False))
            is None
        )

    assert "not configured" not in caplog.text
    builders["registry"].resolve_model_instance.assert_not_called()


def test_unknown_shield_is_skipped(
    mocker: MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    """A shield name that is not configured is logged and skipped."""
    _install(mocker, [_question()])

    with caplog.at_level(logging.WARNING):
        assert ShieldFactory.build_capability(ShieldSettings(id="missing")) is None

    assert "Shield 'missing' is not configured" in caplog.text


def test_question_validity_redaction_and_guardian_are_built(
    mocker: MockerFixture,
) -> None:
    """Each supported shield config builds the matching capability, in order."""
    question = _question()
    redaction = _redaction()
    guardian = _guardian()
    builders = _install(mocker, [question, redaction, guardian])

    capabilities = ShieldFactory.build_capabilities(
        [
            ShieldSettings(id="topic"),
            ShieldSettings(id="pii", enabled=False),
            ShieldSettings(id="missing"),
            ShieldSettings(id="pii"),
            ShieldSettings(id="guardian"),
        ]
    )

    assert len(capabilities) == 3
    question_capability, redaction_capability, guardian_capability = capabilities

    assert isinstance(question_capability, QuestionValidityCapability)
    assert question_capability.model is builders["model"]
    assert (
        question_capability.invalid_question_response
        == question.config.invalid_question_response
    )
    assert question_capability.classifier_instructions is not None
    assert "${allowed}" not in question_capability.classifier_instructions
    assert "${message}" not in question_capability.classifier_instructions
    assert "true" in question_capability.classifier_instructions
    assert "false" in question_capability.classifier_instructions
    builders["registry"].resolve_model_instance.assert_has_calls(
        [
            mocker.call("llm", "openai", "guard-model"),
            mocker.call("llm", "vllm", "granite-guardian"),
        ]
    )

    assert isinstance(redaction_capability, RedactionCapability)
    assert redaction_capability.compiled_rules == tuple(
        redaction.config.compiled_patterns
    )
    assert list(redaction_capability.type) == ["input", "output"]

    assert isinstance(guardian_capability, GraniteGuardian)
    assert guardian_capability.model is builders["guardian_model"]
    assert guardian_capability.check_tokens == 20
    assert [risk.name for risk in guardian_capability.risks] == ["harm"]
    harm = guardian_capability.risks[0]
    assert harm.criteria == "Harmful content"
    assert harm.violation_message == "blocked"
    assert harm.threshold == 0.65
    assert harm.type == ["input"]


def test_question_validity_requires_provider_model_id(mocker: MockerFixture) -> None:
    """A question-validity model id without a provider is rejected."""
    _install(mocker, [_question(model_id="guard-model")])

    with pytest.raises(ValueError, match="provider/model"):
        ShieldFactory.build_capability(ShieldSettings(id="topic"))


def test_question_validity_prompt_without_placeholders_is_kept(
    mocker: MockerFixture,
) -> None:
    """A prompt that is already classifier text is not rewritten."""
    prompt = "Decide if the user message is on topic. Reply true or false."
    shield = SimpleNamespace(
        name="topic",
        config=QuestionValidityConfig(
            model_id="openai/guard-model",
            model_prompt=prompt,
            invalid_question_response="   ",
        ),
    )
    _install(mocker, [shield])

    capability = ShieldFactory.build_capability(ShieldSettings(id="topic"))

    assert isinstance(capability, QuestionValidityCapability)
    assert capability.classifier_instructions == prompt
    assert capability.invalid_question_response == DEFAULT_INVALID_QUESTION_RESPONSE


def test_question_validity_template_uses_true_and_false(mocker: MockerFixture) -> None:
    """Template verdict words become the true/false tokens the classifier reads."""
    shield = SimpleNamespace(
        name="topic",
        config=QuestionValidityConfig(
            model_id="openai/guard-model",
            model_prompt="Reply ${allowed} or ${rejected} for: ${message}",
        ),
    )
    _install(mocker, [shield])

    capability = ShieldFactory.build_capability(ShieldSettings(id="topic"))

    assert isinstance(capability, QuestionValidityCapability)
    instructions = capability.classifier_instructions or ""
    assert "${" not in instructions
    assert "Reply true or false for:" in instructions
    assert "The user message to classify follows this instruction." in instructions


def test_unsupported_shield_config_is_rejected(mocker: MockerFixture) -> None:
    """A shield whose config type is not recognized raises ValueError."""
    _install(mocker, [SimpleNamespace(name="custom", config=SimpleNamespace())])

    with pytest.raises(
        ValueError, match="Unsupported shield config type for shield 'custom'"
    ):
        ShieldFactory.build_capability(ShieldSettings(id="custom"))


def test_granite_guardian_requires_provider_model_id(mocker: MockerFixture) -> None:
    """A Granite Guardian model id without a provider is rejected."""
    shield = _guardian()
    shield.config = shield.config.model_copy(update={"model_id": "granite-guardian"})
    _install(mocker, [shield])

    with pytest.raises(ValueError, match="Granite Guardian model_id must be"):
        ShieldFactory.build_capability(ShieldSettings(id="guardian"))
