"""Generate optional conversation titles after agent runs."""

from __future__ import annotations

from typing import Optional

from pydantic_ai.direct import model_request
from pydantic_ai.exceptions import AgentRunError
from pydantic_ai.messages import ModelRequest

from agent.execution.prepared import PreparedRun
from log import get_logger
from providers.inference.registry import ProviderRegistry
from utils.prompts import get_topic_summary_system_prompt

logger = get_logger(__name__)


async def maybe_topic_summary(
    prepared: PreparedRun,
    input_text: str,
) -> Optional[str]:
    """Generate a short conversation title when the client requested one.

    Args:
        prepared: Resolved state for the run, including model settings.
        input_text: User-visible text to summarize into a title.

    Returns:
        Title text, or None when disabled or the model call fails softly.

    Raises:
        Exception: When the configured provider cannot be resolved.

    """
    if not prepared.generate_topic_summary:
        return None
    model = (
        ProviderRegistry()
        .get_provider(prepared.settings.provider)
        .get_model_instance(prepared.settings.model, "llm")
    )
    try:
        result = await model_request(
            model=model,
            messages=[
                ModelRequest.user_text_prompt(
                    input_text,
                    instructions=get_topic_summary_system_prompt(),
                )
            ],
        )
    except (AgentRunError, RuntimeError) as exc:
        logger.warning("Topic summary generation failed: %s", exc)
        return None
    if result.text is None:
        return None
    text = result.text.strip()
    return text or None
