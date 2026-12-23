"""Unit tests for AG-UI server-mode run resolution."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Final, Optional

import pytest
from fastapi import Request
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai_harness.step_persistence import (
    ContinuableSnapshot,
    InMemoryStepStore,
    RunRecord,
)
from pytest_mock import MockerFixture
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from agui.errors import (
    RunIdConflictError,
    RunThreadMismatchError,
    ServerModeUnavailableError,
)
from agui.run_resolution import (
    AGUIRunResolutionParams,
    _resolve_agui_run,
    resolve_server_mode_run,
)
from conversations.display_history.errors import (
    ConversationAccessDeniedError,
    InvalidConversationIdError,
    TurnNotFoundError,
)
from conversations.display_history.persistence.models import UserConversation, UserTurn
from models.api.requests import AGUIRunAgentInput
from models.config import Action

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("patch_display_history_session"),
]

TEST_USER_ID: Final[str] = "agui-user"
TEST_OTHER_USER_ID: Final[str] = "agui-other-user"
TEST_PROVIDER: Final[str] = "openai"
TEST_MODEL: Final[str] = "gpt-4o-mini"
TEST_INSTANT: Final[datetime] = datetime(2025, 6, 1, 12, 0, 0, tzinfo=UTC)

THREAD_ID = str(uuid.uuid4())
OTHER_THREAD_ID = str(uuid.uuid4())
PARENT_RUN_ID = str(uuid.uuid4())
NEWER_RUN_ID = str(uuid.uuid4())
NEW_RUN_ID = str(uuid.uuid4())


def _messages() -> list[ModelMessage]:
    """Return a two-message exchange used as saved history."""
    return [
        ModelRequest(parts=[UserPromptPart(content="hi")]),
        ModelResponse(parts=[TextPart(content="there")]),
    ]


def _params(
    *,
    thread_id: str = THREAD_ID,
    run_id: str = NEW_RUN_ID,
    parent_run_id: Optional[str] = None,
) -> AGUIRunResolutionParams:
    """Build resolution params for the test user."""
    return AGUIRunResolutionParams(
        user_id=TEST_USER_ID,
        others_allowed=False,
        thread_id=thread_id,
        run_id=run_id,
        parent_run_id=parent_run_id,
    )


def _seed_thread(
    engine: Engine,
    *,
    thread_id: str = THREAD_ID,
    turn_response_ids: tuple[str, ...] = (PARENT_RUN_ID,),
    owner: str = TEST_USER_ID,
) -> None:
    """Insert a conversation with one turn per response id; the last is the tip."""
    with Session(engine) as session:
        session.add(
            UserConversation(
                id=thread_id,
                user_id=owner,
                last_used_model=TEST_MODEL,
                last_used_provider=TEST_PROVIDER,
                message_count=len(turn_response_ids),
                last_response_id=turn_response_ids[-1],
            )
        )
        for number, response_id in enumerate(turn_response_ids, start=1):
            session.add(
                UserTurn(
                    conversation_id=thread_id,
                    turn_number=number,
                    started_at=TEST_INSTANT,
                    completed_at=TEST_INSTANT,
                    provider=TEST_PROVIDER,
                    model=TEST_MODEL,
                    response_id=response_id,
                )
            )
        session.commit()


async def _seeded_step_store(
    run_id: str = PARENT_RUN_ID, conversation_id: str = THREAD_ID
) -> InMemoryStepStore:
    """Return a step store holding one completed run with saved messages."""
    store = InMemoryStepStore()
    await store.register_run(RunRecord(run_id=run_id, conversation_id=conversation_id))
    await store.save_snapshot(
        ContinuableSnapshot(
            run_id=run_id,
            step_index=0,
            messages=_messages(),
            conversation_id=conversation_id,
            state="complete",  # type: ignore[arg-type]
        )
    )
    return store


async def test_new_thread_keeps_client_ids() -> None:
    """An unknown thread starts a conversation under the client's ids."""
    resolved = await _resolve_agui_run(InMemoryStepStore(), _params())
    assert resolved.conversation_id == THREAD_ID
    assert resolved.run_id == NEW_RUN_ID
    assert not resolved.message_history


async def test_existing_thread_loads_history(memory_engine: Engine) -> None:
    """A known thread continues with its saved step history."""
    _seed_thread(memory_engine)
    store = await _seeded_step_store()
    resolved = await _resolve_agui_run(store, _params())

    assert resolved.conversation_id == THREAD_ID
    assert resolved.run_id == NEW_RUN_ID
    assert len(resolved.message_history) == 2


async def test_thread_owned_by_other_user_is_denied(memory_engine: Engine) -> None:
    """A thread owned by someone else is rejected, not treated as new."""
    _seed_thread(memory_engine, owner=TEST_OTHER_USER_ID)

    with pytest.raises(ConversationAccessDeniedError):
        await _resolve_agui_run(InMemoryStepStore(), _params())


@pytest.mark.parametrize(
    "thread_id",
    [
        f"thread_{uuid.uuid4()}",
        "conv_hello",
        "",
        "x" * 300,
        "a" * 48,
        "conv_" + "a" * 48,
    ],
    ids=["custom_prefix", "conv_word", "empty", "too_long", "hex48", "conv_hex48"],
)
async def test_invalid_thread_id_is_rejected(thread_id: str) -> None:
    """Thread ids must be a UUID, optionally with the conv_ prefix."""
    with pytest.raises(InvalidConversationIdError):
        await _resolve_agui_run(InMemoryStepStore(), _params(thread_id=thread_id))


async def test_prefixed_thread_id_is_accepted() -> None:
    """A conv_-prefixed UUID thread id is accepted and kept as is."""
    thread_id = f"conv_{uuid.uuid4()}"

    resolved = await _resolve_agui_run(
        InMemoryStepStore(), _params(thread_id=thread_id)
    )

    assert resolved.conversation_id == thread_id


async def test_run_id_used_by_display_turn_conflicts(memory_engine: Engine) -> None:
    """Reusing a run id that already has a saved turn is rejected."""
    _seed_thread(memory_engine)

    with pytest.raises(RunIdConflictError):
        await _resolve_agui_run(InMemoryStepStore(), _params(run_id=PARENT_RUN_ID))


async def test_run_id_used_in_step_store_conflicts() -> None:
    """Reusing a run id that only exists in the step store is rejected."""
    store = await _seeded_step_store(run_id=NEW_RUN_ID)

    with pytest.raises(RunIdConflictError):
        await _resolve_agui_run(store, _params())


async def test_unknown_parent_run_is_not_found() -> None:
    """A parent run with no saved turn is a client error."""
    with pytest.raises(TurnNotFoundError):
        await _resolve_agui_run(
            InMemoryStepStore(), _params(parent_run_id=str(uuid.uuid4()))
        )


async def test_parent_tip_on_same_thread_continues(memory_engine: Engine) -> None:
    """Continuing from the latest run on the same thread loads its history."""
    _seed_thread(memory_engine)
    store = await _seeded_step_store()

    resolved = await _resolve_agui_run(store, _params(parent_run_id=PARENT_RUN_ID))

    assert resolved.conversation_id == THREAD_ID
    assert resolved.run_id == NEW_RUN_ID
    assert len(resolved.message_history) == 2


async def test_parent_not_tip_on_same_thread_conflicts(memory_engine: Engine) -> None:
    """Branching from an older run inside the same thread is rejected."""
    _seed_thread(memory_engine, turn_response_ids=(PARENT_RUN_ID, NEWER_RUN_ID))

    with pytest.raises(RunThreadMismatchError):
        await _resolve_agui_run(
            InMemoryStepStore(), _params(parent_run_id=PARENT_RUN_ID)
        )


async def test_branch_into_new_thread_loads_parent_history(
    memory_engine: Engine,
) -> None:
    """Branching from an older run into a new thread keeps the new thread id."""
    _seed_thread(memory_engine, turn_response_ids=(PARENT_RUN_ID, NEWER_RUN_ID))
    store = await _seeded_step_store()

    resolved = await _resolve_agui_run(
        store, _params(thread_id=OTHER_THREAD_ID, parent_run_id=PARENT_RUN_ID)
    )

    assert resolved.conversation_id == OTHER_THREAD_ID
    assert resolved.run_id == NEW_RUN_ID
    assert len(resolved.message_history) == 2


async def test_branch_into_existing_thread_conflicts(memory_engine: Engine) -> None:
    """Branching into a thread that already exists is rejected."""
    _seed_thread(memory_engine)
    _seed_thread(
        memory_engine,
        thread_id=OTHER_THREAD_ID,
        turn_response_ids=(str(uuid.uuid4()),),
    )

    with pytest.raises(RunThreadMismatchError):
        await _resolve_agui_run(
            InMemoryStepStore(),
            _params(thread_id=OTHER_THREAD_ID, parent_run_id=PARENT_RUN_ID),
        )


async def test_parent_in_other_users_thread_is_denied(memory_engine: Engine) -> None:
    """Branching from a run in someone else's thread is rejected."""
    _seed_thread(memory_engine, owner=TEST_OTHER_USER_ID)

    with pytest.raises(ConversationAccessDeniedError):
        await _resolve_agui_run(
            InMemoryStepStore(),
            _params(thread_id=OTHER_THREAD_ID, parent_run_id=PARENT_RUN_ID),
        )


async def test_non_uuid_run_id_scheme_is_accepted() -> None:
    """Run ids are opaque, so other client id schemes such as ULIDs are accepted."""
    run_id = "01ARZ3NDEKTSV4RRFFQ69G5FAV"

    resolved = await _resolve_agui_run(InMemoryStepStore(), _params(run_id=run_id))

    assert resolved.run_id == run_id


def _request(authorized_actions: Optional[set[Action]] = None) -> Request:
    """Build a request whose state carries the given authorized actions."""
    request = Request(scope={"type": "http"})
    request.state.authorized_actions = authorized_actions or set()
    return request


def _run_input(
    *,
    mode: Optional[str] = "server",
    thread_id: str = THREAD_ID,
    run_id: str = NEW_RUN_ID,
    parent_run_id: Optional[str] = None,
) -> AGUIRunAgentInput:
    """Build an AG-UI run input; ``mode=None`` omits forwardedProps.mode."""
    payload: dict[str, Any] = {
        "threadId": thread_id,
        "runId": run_id,
        "state": None,
        "messages": [{"id": "msg-1", "role": "user", "content": "Hello"}],
        "tools": [],
        "context": [],
        "forwardedProps": {} if mode is None else {"mode": mode},
    }
    if parent_run_id is not None:
        payload["parentRunId"] = parent_run_id
    return AGUIRunAgentInput.model_validate(payload)


def _patch_step_store(mocker: MockerFixture, store: Optional[InMemoryStepStore]) -> Any:
    """Make AgentHistoryService in run_resolution return ``store``."""
    service_cls = mocker.patch("agui.run_resolution.AgentHistoryService")
    service_cls.return_value.store = store
    return service_cls


@pytest.mark.parametrize("mode", ["client", None], ids=["client", "default"])
async def test_server_mode_run_client_mode_returns_none(
    mocker: MockerFixture, mode: Optional[str]
) -> None:
    """Client mode (explicit or default) resolves nothing and skips the store."""
    service_cls = _patch_step_store(mocker, None)

    resolved = await resolve_server_mode_run(
        _request(), _run_input(mode=mode), TEST_USER_ID
    )

    assert resolved is None
    service_cls.assert_not_called()


async def test_server_mode_run_without_step_store_is_unavailable(
    mocker: MockerFixture,
) -> None:
    """Server mode is rejected when agent step persistence is disabled."""
    _patch_step_store(mocker, None)

    with pytest.raises(ServerModeUnavailableError):
        await resolve_server_mode_run(_request(), _run_input(), TEST_USER_ID)


async def test_server_mode_run_new_thread_keeps_client_ids(
    mocker: MockerFixture,
) -> None:
    """A new thread in server mode resolves to the client's thread and run ids."""
    _patch_step_store(mocker, InMemoryStepStore())

    resolved = await resolve_server_mode_run(_request(), _run_input(), TEST_USER_ID)

    assert resolved is not None
    assert resolved.conversation_id == THREAD_ID
    assert resolved.run_id == NEW_RUN_ID
    assert not resolved.message_history


async def test_server_mode_run_existing_thread_loads_history(
    mocker: MockerFixture, memory_engine: Engine
) -> None:
    """An existing thread in server mode loads its stored history."""
    _seed_thread(memory_engine)
    _patch_step_store(mocker, await _seeded_step_store())

    resolved = await resolve_server_mode_run(_request(), _run_input(), TEST_USER_ID)

    assert resolved is not None
    assert len(resolved.message_history) == 2


async def test_server_mode_run_other_users_thread_is_denied(
    mocker: MockerFixture, memory_engine: Engine
) -> None:
    """Without READ_OTHERS_CONVERSATIONS another user's thread is rejected."""
    _seed_thread(memory_engine, owner=TEST_OTHER_USER_ID)
    _patch_step_store(mocker, await _seeded_step_store())

    with pytest.raises(ConversationAccessDeniedError):
        await resolve_server_mode_run(_request(), _run_input(), TEST_USER_ID)


async def test_server_mode_run_read_others_allows_other_users_thread(
    mocker: MockerFixture, memory_engine: Engine
) -> None:
    """READ_OTHERS_CONVERSATIONS on the request lets the user read the thread."""
    _seed_thread(memory_engine, owner=TEST_OTHER_USER_ID)
    _patch_step_store(mocker, await _seeded_step_store())

    resolved = await resolve_server_mode_run(
        _request({Action.READ_OTHERS_CONVERSATIONS}), _run_input(), TEST_USER_ID
    )

    assert resolved is not None
    assert len(resolved.message_history) == 2


async def test_server_mode_run_forwards_parent_run_id(
    mocker: MockerFixture, memory_engine: Engine
) -> None:
    """parentRunId is used, so branching into a new thread loads parent history."""
    _seed_thread(memory_engine)
    _patch_step_store(mocker, await _seeded_step_store())

    resolved = await resolve_server_mode_run(
        _request(),
        _run_input(thread_id=OTHER_THREAD_ID, parent_run_id=PARENT_RUN_ID),
        TEST_USER_ID,
    )

    assert resolved is not None
    assert resolved.conversation_id == OTHER_THREAD_ID
    assert len(resolved.message_history) == 2
