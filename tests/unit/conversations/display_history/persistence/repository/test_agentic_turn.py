"""Tests for agentic turn display history in the database."""

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from conversations.display_history.agentic.models import AgentTurnSummary
from conversations.display_history.agentic.models.content import TextContentPart
from conversations.display_history.agentic.models.turn_items import (
    MessageTurnItem,
    ToolResultTurnItem,
    ToolsetInfo,
)
from conversations.display_history.persistence.repository.agentic_turn import (
    delete_agentic_turn,
    get_agentic_turn,
    insert_agentic_turn,
    list_agentic_turns_for_conversation,
)
from tests.unit.conversations.display_history.persistence.sample_rows import (
    TEST_CONVERSATION_ID,
    TEST_TURN_NUMBER,
    seed_sample_conversation_and_turn,
)


@pytest.mark.usefixtures("patch_display_history_session")
def test_agentic_turn_repository_round_trip(memory_engine: Engine) -> None:
    """Inserted rows can be loaded, listed, and deleted."""
    with Session(memory_engine) as session:
        conversation_id, turn_number = seed_sample_conversation_and_turn(session)

    summary = AgentTurnSummary(
        status="completed",
        input=[MessageTurnItem(id="u1", role="user", content=[])],
    )
    inserted = insert_agentic_turn(conversation_id, turn_number, summary)
    assert inserted.status == "completed"

    loaded = get_agentic_turn(conversation_id, turn_number)
    assert loaded is not None
    assert loaded.input_items[0]["id"] == "u1"

    listed = list_agentic_turns_for_conversation(conversation_id)
    assert len(listed) == 1

    assert delete_agentic_turn(conversation_id, turn_number) is True
    assert get_agentic_turn(conversation_id, turn_number) is None
    assert delete_agentic_turn(conversation_id, turn_number) is False
    assert get_agentic_turn(TEST_CONVERSATION_ID, TEST_TURN_NUMBER) is None


@pytest.mark.usefixtures("patch_display_history_session")
def test_insert_agentic_turn_redacts_shell_history(memory_engine: Engine) -> None:
    """Stored input and output items have <shell_history> blocks redacted."""
    with Session(memory_engine) as session:
        conversation_id, turn_number = seed_sample_conversation_and_turn(session)

    secret = "<shell_history>export TOKEN=s3cret</shell_history>"
    summary = AgentTurnSummary(
        status="completed",
        input=[
            MessageTurnItem(
                id="u1",
                role="user",
                content=[TextContentPart(text=f"fix this {secret}")],
            )
        ],
        output=[
            MessageTurnItem(
                id="a1",
                role="assistant",
                content=[TextContentPart(text=f"you ran {secret}")],
            )
        ],
    )
    insert_agentic_turn(conversation_id, turn_number, summary)

    loaded = get_agentic_turn(conversation_id, turn_number)
    assert loaded is not None
    redacted = "<shell_history>[REDACTED]</shell_history>"
    assert loaded.input_items[0]["content"][0]["text"] == f"fix this {redacted}"
    assert loaded.output_items[0]["content"][0]["text"] == f"you ran {redacted}"


@pytest.mark.usefixtures("patch_display_history_session")
def test_insert_agentic_turn_redacts_shell_history_in_tool_result_keys(
    memory_engine: Engine,
) -> None:
    """Structured tool results have <shell_history> blocks redacted from keys."""
    with Session(memory_engine) as session:
        conversation_id, turn_number = seed_sample_conversation_and_turn(session)

    summary = AgentTurnSummary(
        status="completed",
        output=[
            ToolResultTurnItem(
                id="t1",
                call_id="c1",
                status="success",
                content={
                    "<shell_history>export TOKEN=s3cret</shell_history>": "x",
                    "exit_code": 0,
                },
                toolset=ToolsetInfo(type="function"),
            )
        ],
    )
    insert_agentic_turn(conversation_id, turn_number, summary)

    loaded = get_agentic_turn(conversation_id, turn_number)
    assert loaded is not None
    assert loaded.output_items[0]["content"] == {
        "<shell_history>[REDACTED]</shell_history>": "x",
        "exit_code": 0,
    }
    assert "s3cret" not in str(loaded.output_items)
