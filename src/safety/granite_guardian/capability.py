"""``GraniteGuardian``: one safety capability that scores Granite Guardian risks.

A ``granite_guardian`` shield lists several independent risks (for example jailbreak,
harm, groundedness). Each risk names the guard points it applies to. :class:`GraniteGuardian`
is one :class:`~safety.base.AbstractSafetyCapability` whose ``type`` is those points.
``evaluate`` scores the risks for the point that called it, in parallel, and combines
the verdicts.

The class does not depend on service configuration. It takes plain :class:`Risk` values
and a pydantic-ai ``Model``. The shield factory resolves that model from the provider
registry and maps configured risk definitions onto :class:`Risk`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Optional

from pydantic_ai.direct import model_request
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.messages import ModelRequest
from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIChatModelSettings
from pydantic_ai.tools import AgentDepsT

from safety.base import AbstractSafetyCapability
from safety.granite_guardian.types import Risk
from safety.granite_guardian.utils import build_guardian_block, is_safe
from safety.types import GuardPoint, GuardrailResult


@dataclass
class GraniteGuardian(AbstractSafetyCapability[AgentDepsT]):
    """Screens each guard point for the risks that apply to it.

    Attach the same way any other safety capability is attached, or call
    :meth:`evaluate` directly. ``type`` is the guard points named by ``risks``,
    so a hook runs only where some risk applies. A call without ``point`` scores
    every risk. A call from an input, output, or tool hook scores only the risks
    whose ``type`` includes that point. An empty matching set allows without a
    model call.
    """

    risks: Sequence[Risk] = field(default_factory=list)
    """Risks to screen for. Their ``type`` values also set this shield's ``type``."""

    model: Model = field(kw_only=True)
    """The Granite Guardian model each risk check is sent to."""

    type: Sequence[GuardPoint] = field(init=False)
    """Guard points this shield registers, derived from ``risks`` in ``__post_init__``."""

    def __post_init__(self) -> None:
        """Set ``type`` from the guard points named by ``risks``, in that order."""
        points: list[GuardPoint] = []
        for risk in self.risks:
            for point in risk.type:
                if point not in points:
                    points.append(point)
        self.type = points

    async def evaluate(
        self, prompt: str, *, point: Optional[GuardPoint] = None
    ) -> GuardrailResult:
        """Score ``prompt`` against the risks for ``point`` and return one verdict.

        Calls ``model.request`` directly (via ``pydantic_ai.direct.model_request``)
        instead of running an ``Agent``: each check needs no tools, output schema,
        or agent-graph machinery, just the one request/response pair scored by its
        logprobs. The requests run together. No matching risks allows without a
        model call. Any block wins, and block messages are joined in risk order.

        Parameters:
            prompt: Text to screen.
            point: Guard point to filter risks by. ``None`` scores every risk.

        Returns:
            The combined allow or block verdict.

        Raises:
            UnexpectedModelBehavior: If a response is missing the
                ``provider_details`` or ``logprobs`` the verdict is scored from.

        """
        risks = [risk for risk in self.risks if point is None or point in risk.type]

        async def evaluate_risk(risk: Risk) -> GuardrailResult:
            """Score ``prompt`` against one risk's criteria."""
            request = ModelRequest.user_text_prompt(
                prompt,
                instructions=build_guardian_block(
                    risk.criteria, think=risk.enable_thinking
                ),
            )
            response = await model_request(
                model=self.model,
                messages=[request],
                model_settings=OpenAIChatModelSettings(
                    openai_logprobs=True, openai_top_logprobs=20
                ),
            )
            if not response.provider_details:
                raise UnexpectedModelBehavior(
                    "No provider_details in Granite Guardian's response"
                )

            logprobs = response.provider_details.get("logprobs")
            if not logprobs:
                raise UnexpectedModelBehavior(
                    "No logprobs field in Granite Guardian's provider_details"
                )

            if is_safe(risk.threshold, logprobs):
                return GuardrailResult.allow()
            return GuardrailResult.block(message=risk.violation_message)

        results = await asyncio.gather(*(evaluate_risk(risk) for risk in risks))
        return GuardrailResult.combine(results)
