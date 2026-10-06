"""Question validity capability for filtering off-topic user queries.

This module implements a guardrail that classifies user questions as
Kubernetes/OpenShift-related or not (It can be customized to any
topic as well), using an LLM-based check before the main agent
processes the request. Invalid questions skip the main model call
with a predefined response via ``SkipModelRequest``, so streaming
still receives part events for the refusal.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from string import Template
from typing import TYPE_CHECKING, Optional
from uuid import uuid4

from pydantic_ai import RunContext
from pydantic_ai.capabilities import WrapModelRequestHandler
from pydantic_ai.direct import model_request
from pydantic_ai.exceptions import SkipModelRequest
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    UserContent,
)
from pydantic_ai.models import Model, ModelRequestContext
from pydantic_ai.models.openai import OpenAIResponsesModelSettings

from client.ogx import AsyncOgxClientHolder
from constants import DEFAULT_INVALID_QUESTION_RESPONSE
from log import get_logger
from models.common.moderation import (
    ShieldModerationBlocked,
    ShieldModerationPassed,
    ShieldModerationResult,
)
from pydantic_ai_lightspeed.capabilities.base import AbstractSafetyCapability
from pydantic_ai_lightspeed.capabilities.utils import (
    extract_conversation_id,
    message_to_str,
)
from pydantic_ai_lightspeed.ogx import OgxResponsesModel
from utils.blocked_turns import SHIELD_BLOCKED_METADATA_KEY
from utils.conversations import append_turn_to_conversation

if TYPE_CHECKING:
    from models.config import (
        QuestionValidityConfig,
    )

logger = get_logger(__name__)

SUBJECT_REJECTED = "REJECTED"
SUBJECT_ALLOWED = "ALLOWED"


@dataclass
class QuestionValidity(AbstractSafetyCapability):
    """Block or modify user input based on a guardrail check.

    The guard function receives the user prompt and returns True if safe.

    Example:
        ```python
        from pydantic_ai import Agent
        from pydantic_ai.models.openai import OpenAIResponsesModel

        model = OpenAIResponsesModel("gpt-5.6-luna")
        agent = Agent("openai:gpt-4.1", capabilities=[QuestionValidity(model)])
        ```

    """

    config: QuestionValidityConfig
    _model: Model = field(init=False)

    def __post_init__(self) -> None:
        """Initialize the model instance from the configured model ID."""
        ogx_client = AsyncOgxClientHolder().get_client()

        self._model = OgxResponsesModel.from_ogx_client(
            self.config.model_id,
            ogx_client,
            model_settings=OpenAIResponsesModelSettings(openai_store=False),
        )

    def _build_prompt(self, message: Optional[str | Sequence[UserContent]]) -> str:
        """Build the classification prompt from the user message.

        Parameters:
            message: The user input as a string, sequence of user content, or None.

        Returns:
            The rendered prompt string ready to send to the validity model.

        """
        return Template(self.config.model_prompt).substitute(
            message=message_to_str(message),
            allowed=SUBJECT_ALLOWED,
            rejected=SUBJECT_REJECTED,
        )

    def _is_allowed(self, result: ModelResponse) -> bool:
        """Return whether a classifier response allows the question through."""
        return result.text is not None and result.text.strip() == SUBJECT_ALLOWED

    def _invalid_question_response_text(self) -> str:
        """Return the configured refusal text, falling back when it is blank."""
        response = self.config.invalid_question_response
        if not response.strip():
            return DEFAULT_INVALID_QUESTION_RESPONSE
        return response

    async def _classify(
        self, message: Optional[str | Sequence[UserContent]]
    ) -> ModelResponse:
        """Ask the validity model whether the user message is in topic."""
        return await model_request(
            model=self._model,
            messages=[ModelRequest.user_text_prompt(self._build_prompt(message))],
        )

    async def _persist_rejection(self, ctx: RunContext) -> None:
        """Append the rejected user question and refusal to the conversation."""
        user_message = message_to_str(ctx.prompt)
        conversation_id = extract_conversation_id(ctx.model)
        if conversation_id is not None:
            await append_turn_to_conversation(
                AsyncOgxClientHolder().get_client(),
                conversation_id,
                user_message,
                self._invalid_question_response_text(),
            )
        else:
            logger.warning(
                "Unable to determine conversation ID from model settings; "
                "skipping v1/conversation persistence for rejected question."
            )

    def _refusal_response(self) -> ModelResponse:
        """Return the synthetic main-model response used for a rejected question."""
        return ModelResponse(
            [TextPart(self._invalid_question_response_text())],
            finish_reason="stop",
            metadata={SHIELD_BLOCKED_METADATA_KEY: True},
        )

    async def wrap_model_request(
        self,
        ctx: RunContext,
        *,
        request_context: ModelRequestContext,
        handler: WrapModelRequestHandler,
    ) -> ModelResponse:
        """Classify the user prompt before the main model request.

        On the first model step, the validity model classifies the prompt.
        Allowed questions call ``handler`` so the main model runs. Rejected
        questions persist the turn and raise ``SkipModelRequest`` with the
        configured refusal, which pydantic-ai replays as stream part events
        without calling the main model.

        Later model steps (tool loops) skip classification.

        Parameters:
            ctx: The run context containing the user prompt and usage tracker.
            request_context: Prepared main-model request context.
            handler: The handler that invokes the main model.

        Returns:
            The main model response, or the refusal when the question is
            rejected (via ``SkipModelRequest``).

        Raises:
            SkipModelRequest: When the question is off-topic. The exception
                carries the refusal ``ModelResponse``.

        """
        if ctx.run_step != 1:
            return await handler(request_context)

        result = await self._classify(ctx.prompt)
        ctx.usage.incr(result.usage)

        if self._is_allowed(result):
            return await handler(request_context)

        await self._persist_rejection(ctx)
        raise SkipModelRequest(self._refusal_response())

    async def run(self, input_text: str) -> ShieldModerationResult:
        """Run question-validity check and return a moderation result."""
        result = await self._classify(input_text)

        if self._is_allowed(result):
            return ShieldModerationPassed()

        return ShieldModerationBlocked(
            message=self._invalid_question_response_text(),
            moderation_id=f"modr-{uuid4()}",
        )
