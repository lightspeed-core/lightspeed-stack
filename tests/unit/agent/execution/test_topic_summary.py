"""Tests for optional conversation title generation."""

import pytest
from pydantic_ai.exceptions import AgentRunError
from pydantic_ai.messages import UserPromptPart
from pytest_mock import MockerFixture

from agent.execution.topic_summary import maybe_topic_summary
from tests.unit.agent.execution.helpers import make_prepared


def _patch_title_model(mocker: MockerFixture) -> None:
    """Stub provider lookup used by maybe_topic_summary."""
    provider = mocker.MagicMock()
    provider.get_model_instance.return_value = object()
    mocker.patch(
        "agent.execution.topic_summary.ProviderRegistry",
        return_value=mocker.MagicMock(
            get_provider=mocker.MagicMock(return_value=provider)
        ),
    )
    mocker.patch(
        "agent.execution.topic_summary.get_topic_summary_system_prompt",
        return_value="summarize",
    )


@pytest.mark.asyncio
async def test_skipped_when_disabled(mocker: MockerFixture) -> None:
    """No model call when the client did not ask for a title."""
    model_request = mocker.patch(
        "agent.execution.topic_summary.model_request", new=mocker.AsyncMock()
    )

    assert await maybe_topic_summary(make_prepared(), "hello") is None
    model_request.assert_not_called()


@pytest.mark.asyncio
async def test_returns_stripped_title_from_user_text(mocker: MockerFixture) -> None:
    """The title model sees the user text and the summary prompt."""
    _patch_title_model(mocker)
    model_request = mocker.patch(
        "agent.execution.topic_summary.model_request",
        new=mocker.AsyncMock(return_value=mocker.MagicMock(text="  title  ")),
    )

    result = await maybe_topic_summary(
        make_prepared(generate_topic_summary=True), "first question"
    )

    assert result == "title"
    model_request.assert_awaited_once()
    assert model_request.await_args is not None
    request_message = model_request.await_args.kwargs["messages"][0]
    assert request_message.instructions == "summarize"
    user_parts = [
        part for part in request_message.parts if isinstance(part, UserPromptPart)
    ]
    assert [part.content for part in user_parts] == ["first question"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [AgentRunError("nope"), None],
    ids=["agent_run_error", "missing_text"],
)
async def test_soft_failures_return_none(
    mocker: MockerFixture, error: AgentRunError | None
) -> None:
    """Model errors and empty text are skipped without raising."""
    _patch_title_model(mocker)
    if error is not None:
        mocker.patch(
            "agent.execution.topic_summary.model_request",
            new=mocker.AsyncMock(side_effect=error),
        )
    else:
        mocker.patch(
            "agent.execution.topic_summary.model_request",
            new=mocker.AsyncMock(return_value=mocker.MagicMock(text=None)),
        )

    assert (
        await maybe_topic_summary(make_prepared(generate_topic_summary=True), "hello")
        is None
    )
