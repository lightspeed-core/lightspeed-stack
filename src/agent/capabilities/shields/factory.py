"""Factory for building shield capabilities from shield settings."""

from string import Template
from typing import Any, Optional

from pydantic_ai.models import Model

from agent.types.settings import ShieldSettings
from configuration import configuration
from log import get_logger
from models.config import (
    GraniteGuardianConfig,
    QuestionValidityConfig,
    RedactionConfig,
)
from providers.inference.registry import ProviderRegistry
from safety.base import AbstractSafetyCapability
from safety.granite_guardian.capability import GraniteGuardian
from safety.granite_guardian.types import Risk
from safety.question_validity.capability import QuestionValidityCapability
from safety.redaction.capability import RedactionCapability
from utils.query import extract_provider_and_model_from_model_id

logger = get_logger(__name__)


class ShieldFactory:
    """Factory for building shield capabilities."""

    @staticmethod
    def build_capability(
        settings: ShieldSettings,
    ) -> Optional[AbstractSafetyCapability[Any]]:
        """Build a shield capability from shield settings.

        The shield named by ``settings.id`` is loaded from the process-wide
        configuration. Disabled settings and unknown names produce no
        capability.

        Question validity and Granite Guardian both resolve ``model_id``
        (``provider/model``) through the provider registry. Question
        validity adapts its prompt template to the true/false classifier.
        Redaction forwards the configuration's compiled rules, including
        each rule's replacement and case flag. Granite Guardian maps
        enabled risks onto :class:`Risk` values. Configured ``parallel``
        batching is not applied; every enabled risk is scored together.

        Parameters:
            settings: Shield settings.

        Returns:
            A shield capability, or ``None`` when the shield is disabled or
            no matching named shield is configured.

        Raises:
            ValueError: If the matching shield uses an unsupported config
                type, or a question-validity or Granite Guardian
                ``model_id`` is not ``provider/model``.
            InferenceError: If a question-validity or Granite Guardian model
                cannot be resolved from the provider registry.

        """
        if not settings.enabled:
            return None

        shield = next(
            (
                configured
                for configured in configuration.shields
                if configured.name == settings.id
            ),
            None,
        )

        if shield is None:
            logger.warning(
                "Shield '%s' is not configured; skipping shield capability",
                settings.id,
            )
            return None

        match shield.config:
            case QuestionValidityConfig() as config:
                response = config.invalid_question_response
                return QuestionValidityCapability(
                    model=_resolve_model(config.model_id, "Question validity"),
                    invalid_question_response=response if response.strip() else None,
                    classifier_instructions=_classifier_instructions(
                        config.model_prompt
                    ),
                )
            case RedactionConfig() as config:
                return RedactionCapability(
                    compiled_rules=tuple(config.compiled_patterns)
                )
            case GraniteGuardianConfig() as config:
                return GraniteGuardian(
                    risks=_granite_guardian_risks(config),
                    model=_resolve_model(config.model_id, "Granite Guardian"),
                    check_tokens=config.streaming_output_check_interval_tokens,
                )
            case _:
                raise ValueError(
                    f"Unsupported shield config type for shield '{shield.name}': "
                    f"{type(shield.config).__name__}"
                )

    @staticmethod
    def build_capabilities(
        settings: list[ShieldSettings],
    ) -> list[AbstractSafetyCapability[Any]]:
        """Build shield capabilities from all shield settings.

        Parameters:
            settings: Shield settings to turn into capabilities.

        Returns:
            One capability per enabled setting that matches a configured
            shield name, in the same order.

        """
        if not settings:
            return []

        return [
            capability
            for setting in settings
            if (capability := ShieldFactory.build_capability(setting)) is not None
        ]


def _resolve_model(model_id: str, shield: str) -> Model:
    """Resolve a shield ``provider/model`` id from the provider registry.

    Parameters:
        model_id: Catalog id in ``provider/model`` form.
        shield: Shield kind named in the error when ``model_id`` is incomplete.

    Returns:
        The provider registry's LLM for that pair.

    Raises:
        ValueError: If ``model_id`` does not include a provider.
        InferenceError: If the provider or model is not available.

    """
    provider_id, catalog_model = extract_provider_and_model_from_model_id(model_id)
    if not provider_id or not catalog_model:
        raise ValueError(f"{shield} model_id must be provider/model, got {model_id!r}")
    return ProviderRegistry().resolve_model_instance("llm", provider_id, catalog_model)


def _classifier_instructions(model_prompt: str) -> str:
    """Adapt a question-validity prompt to the true/false classifier.

    Configured prompts are ``string.Template`` strings. ``${allowed}`` and
    ``${rejected}`` become ``true`` and ``false``, which is what
    :class:`QuestionValidityCapability` reads. ``${message}`` is the user
    prompt and is sent separately, so that placeholder is removed.

    Parameters:
        model_prompt: Prompt from question-validity configuration.

    Returns:
        Classifier instructions for the capability.

    """
    has_message = "${message}" in model_prompt or "$message" in model_prompt
    without_message = model_prompt.replace("${message}", "").replace("$message", "")
    instructions = (
        Template(without_message)
        .safe_substitute(allowed="true", rejected="false")
        .strip()
    )
    if not has_message:
        return instructions
    return (
        f"{instructions}\n\n"
        "The user message to classify follows this instruction. "
        "Respond with exactly one word, true or false."
    )


def _granite_guardian_risks(config: GraniteGuardianConfig) -> list[Risk]:
    """Map enabled Granite Guardian risk definitions onto :class:`Risk`.

    Parameters:
        config: Granite Guardian shield configuration.

    Returns:
        Enabled risks in configuration order. ``description`` becomes
        ``criteria`` and ``points`` becomes ``type``.

    """
    return [
        Risk(
            name=risk.name,
            criteria=risk.description,
            violation_message=risk.violation_message,
            threshold=risk.threshold,
            enable_thinking=risk.enable_thinking,
            type=list(risk.points),
        )
        for risk in config.risks
        if risk.enabled
    ]
