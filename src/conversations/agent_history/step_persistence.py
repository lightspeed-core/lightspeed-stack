"""StepPersistence that also saves runs paused on deferred tool calls."""

from typing import Any

from pydantic_ai import DeferredToolRequests, RunContext
from pydantic_ai.run import AgentRunResult
from pydantic_ai.tools import AgentDepsT
from pydantic_ai_harness.step_persistence import StepPersistence


class DeferredAwareStepPersistence(StepPersistence[AgentDepsT]):
    """StepPersistence that saves runs ending in ``DeferredToolRequests``.

    A run that ends on a deferred tool call (a frontend tool, or a tool that
    needs approval) finishes successfully but leaves that call unanswered.
    The harness saves snapshots only when every tool call has a result, so
    such a run gets no snapshot, and the next request, which carries the
    tool result, would start with no history.

    This subclass saves the final history of such a run as an
    ``interrupted`` snapshot, the harness's state for histories with open
    tool calls. History loading already reads interrupted snapshots
    (``include_interrupted=True``), so the next request continues from it.
    """

    async def after_run(
        self,
        ctx: RunContext[AgentDepsT],
        *,
        result: AgentRunResult[Any],
    ) -> AgentRunResult[Any]:
        """Save a paused run's history, then let the harness finish the run.

        No check against the harness's boundary snapshots is needed: those
        are saved only when every tool call has a result, and a run ending
        in ``DeferredToolRequests`` always has an open one.

        Parameters:
            ctx: Context of the run that ended.
            result: The run's result.

        Returns:
            The result from the harness's ``after_run``, unchanged.

        """
        if isinstance(result.output, DeferredToolRequests):
            await self._save_snapshot(
                run_id=self._effective_run_id(ctx),
                step_index=ctx.run_step,
                messages=list(result.all_messages()),
                conversation_id=ctx.conversation_id,
                parent_run_id=self.parent_run_id,
                agent_name=self.agent_name,
                state="interrupted",
            )
        # Records `run_completed`. Its own fallback save skips this history
        # because of the open tool call, so nothing is saved twice.
        return await super().after_run(ctx, result=result)
