"""Resolve conversation ids and history for AG-UI server-mode runs.

AG-UI clients own the ids, unlike the Responses API:

* ``thread_id`` is always sent and is used as the conversation id, even for
  a thread Lightspeed has not seen yet.
* ``run_id`` names the run being started, not a prior run.
* ``parent_run_id`` (optional) is the run to continue or branch from.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Optional

from fastapi import Request
from pydantic_ai.messages import ModelMessage
from pydantic_ai_harness.step_persistence import StepStore

from agui.errors import (
    RunIdConflictError,
    RunThreadMismatchError,
    ServerModeUnavailableError,
)
from conversations.agent_history.history import (
    load_conversation_history,
    load_run_history,
)
from conversations.agent_history.ids import _CONVERSATION_PREFIX
from conversations.agent_history.models import ResolvedAgentRun
from conversations.agent_history.service import AgentHistoryService
from conversations.display_history.access import get_user_conversation
from conversations.display_history.context_resolution import (
    get_continuation_turn,
    is_conversation_tip,
    plan_conversation_continuation,
)
from conversations.display_history.errors import (
    ConversationNotFoundError,
    InvalidConversationIdError,
)
from conversations.display_history.persistence.repository.conversation import (
    get_conversation_by_id,
)
from conversations.display_history.persistence.repository.turn import (
    turn_exists_for_response_id,
)
from log import get_logger
from models.api.requests.agui import AGUIRunAgentInput
from models.config import Action

logger = get_logger(__name__)


@dataclass(frozen=True)
class AGUIRunResolutionParams:
    """Continuation inputs from an AG-UI server-mode request.

    Attributes:
        user_id: User making the request.
        others_allowed: Whether other users' conversations are readable.
        thread_id: Client thread id, used as the conversation id.
        run_id: Client id for the run being started.
        parent_run_id: Run to continue or branch from, if any.

    """

    user_id: str
    others_allowed: bool
    thread_id: str
    run_id: str
    parent_run_id: Optional[str] = None


def _validate_thread_id(thread_id: str) -> None:
    """Validate a thread id; only a UUID or conv_<UUID> is accepted."""
    try:
        uuid.UUID(thread_id.removeprefix(_CONVERSATION_PREFIX))
    except ValueError as exc:
        logger.error("Invalid AG-UI thread ID format: %s", thread_id)
        raise InvalidConversationIdError(thread_id) from exc


async def _ensure_run_id_unused(step_store: StepStore, run_id: str) -> None:
    """Reject a client-chosen run id that already names a saved run.

    Args:
        step_store: Agent step store.
        run_id: Id the client chose for the new run.

    Raises:
        RunIdConflictError: A display turn or step-store run already uses it.

    """
    if turn_exists_for_response_id(run_id):
        raise RunIdConflictError(run_id)
    if await step_store.get_run(run_id=run_id):
        raise RunIdConflictError(run_id)


async def _load_branch_history(
    step_store: StepStore,
    *,
    thread_id: str,
    parent_run_id: str,
    user_id: str,
    others_allowed: bool,
) -> list[ModelMessage]:
    """Load history for a run that continues from ``parent_run_id``.

    Rules, based on which thread the client sent:

    * Same thread as the parent run: the parent must be the thread's latest
      run, so the conversation stays linear.
    * Different thread: a branch into a new thread, so that thread must not
      exist yet.

    Args:
        step_store: Agent step store.
        thread_id: Client thread id for the new run.
        parent_run_id: Run to continue from.
        user_id: User making the request.
        others_allowed: Whether other users' conversations are readable.

    Returns:
        Messages up to and including the parent run.

    Raises:
        TurnNotFoundError: No saved turn exists for ``parent_run_id``.
        ConversationAccessDeniedError: User may not read the parent thread.
        RunThreadMismatchError: The thread and parent run are incompatible.

    """
    parent_turn = get_continuation_turn(parent_run_id)
    parent_conversation = get_user_conversation(
        parent_turn.conversation_id, user_id, others_allowed
    )
    if thread_id == parent_conversation.id:
        if not is_conversation_tip(parent_conversation.last_response_id, parent_run_id):
            raise RunThreadMismatchError(
                thread_id,
                parent_run_id,
                "parent run is not the latest run in this thread; "
                "branch into a new thread_id instead",
            )
    elif get_conversation_by_id(thread_id) is not None:
        raise RunThreadMismatchError(
            thread_id,
            parent_run_id,
            "parent run belongs to a different thread, and this thread "
            "already exists; branch into a new thread_id instead",
        )
    return await load_run_history(step_store, parent_run_id)


async def _load_thread_history(
    step_store: StepStore,
    *,
    thread_id: str,
    user_id: str,
    others_allowed: bool,
) -> list[ModelMessage]:
    """Load history for a normal turn on ``thread_id``.

    An unknown thread is a new conversation rather than an error, because
    AG-UI clients always send ``thread_id``.

    Args:
        step_store: Agent step store.
        thread_id: Client thread id for the new run.
        user_id: User making the request.
        others_allowed: Whether other users' conversations are readable.

    Returns:
        Prior messages, or an empty list for a new thread.

    Raises:
        ConversationAccessDeniedError: The thread belongs to another user.

    """
    try:
        plan = plan_conversation_continuation(thread_id, user_id, others_allowed)
    except ConversationNotFoundError:
        return []
    return await load_conversation_history(step_store, plan.conversation_id)


async def _resolve_agui_run(
    step_store: StepStore,
    params: AGUIRunResolutionParams,
) -> ResolvedAgentRun:
    """Resolve conversation ids and history for an AG-UI server-mode run.

    ``thread_id`` must be a UUID, optionally with the ``conv_`` prefix, and
    ``run_id`` must not already be in use. Run ids are opaque client tokens
    and are not format checked; an unknown ``parent_run_id`` is simply not
    found.

    The caller should pass the conversation id unchanged and ``run_id`` to
    the agent run, and persist the turn with the same ids.

    Args:
        step_store: Agent step store.
        params: User, access flags, and the AG-UI thread and run ids.

    Returns:
        The client's run id, the thread id as sent, and prior messages.

    Raises:
        InvalidConversationIdError: ``thread_id`` is not a UUID or
            ``conv_``-prefixed UUID.
        RunIdConflictError: ``run_id`` is already in use.
        ConversationAccessDeniedError: User may not read the relevant thread.
        TurnNotFoundError: ``parent_run_id`` has no saved turn.
        RunThreadMismatchError: ``thread_id`` cannot continue from
            ``parent_run_id``.

    """
    _validate_thread_id(params.thread_id)

    await _ensure_run_id_unused(step_store, params.run_id)

    if params.parent_run_id is not None:
        history = await _load_branch_history(
            step_store,
            thread_id=params.thread_id,
            parent_run_id=params.parent_run_id,
            user_id=params.user_id,
            others_allowed=params.others_allowed,
        )
    else:
        history = await _load_thread_history(
            step_store,
            thread_id=params.thread_id,
            user_id=params.user_id,
            others_allowed=params.others_allowed,
        )

    return ResolvedAgentRun.continue_conversation(
        conversation_id=params.thread_id,
        message_history=history,
        run_id=params.run_id,
    )


async def resolve_server_mode_run(
    request: Request, run_input: AGUIRunAgentInput, user_id: str
) -> Optional[ResolvedAgentRun]:
    """Resolve conversation ids and stored history for a server-mode request.

    Client mode (``forwarded_props.mode`` is not ``"server"``) keeps history
    on the client, so nothing is resolved and None is returned. In server
    mode the step store is required, and the request's thread, run, and
    parent run ids are checked and resolved by ``_resolve_agui_run``.

    Args:
        request: Incoming request; its authorized actions decide whether other
            users' conversations are readable.
        run_input: AG-UI run input carrying the mode and the thread, run, and
            parent run ids.
        user_id: User making the request.

    Returns:
        The resolved run in server mode, or None in client mode.

    Raises:
        ServerModeUnavailableError: Server mode was requested but agent step
            persistence is disabled.
        InvalidConversationIdError: ``thread_id`` is not a UUID or
            ``conv_``-prefixed UUID.
        RunIdConflictError: ``run_id`` is already in use.
        ConversationAccessDeniedError: User may not read the relevant thread.
        TurnNotFoundError: ``parent_run_id`` has no saved turn.
        RunThreadMismatchError: ``thread_id`` cannot continue from
            ``parent_run_id``.

    """
    if run_input.forwarded_props.mode != "server":
        return None
    # Server mode needs the step store for history; without it every run
    # would start empty while display history is still recorded.
    step_store = AgentHistoryService().store
    if step_store is None:
        raise ServerModeUnavailableError()
    params = AGUIRunResolutionParams(
        user_id=user_id,
        others_allowed=Action.READ_OTHERS_CONVERSATIONS
        in request.state.authorized_actions,
        thread_id=run_input.thread_id,
        run_id=run_input.run_id,
        parent_run_id=run_input.parent_run_id,
    )
    return await _resolve_agui_run(step_store, params)
