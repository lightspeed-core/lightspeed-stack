"""Unit tests for skill settings built from configuration."""

from pathlib import Path
from types import SimpleNamespace

from pytest_mock import MockerFixture

from agent.types.settings.skill import SkillSettings
from models.api.requests import AGUIForwardedProps, QueryRequest
from models.api.requests.responses import ResponsesRequest
from models.config import SkillsConfiguration


def _query() -> QueryRequest:
    """Build a query. Skill selection does not read it."""
    return QueryRequest(query="What is Kubernetes?")


def _responses() -> ResponsesRequest:
    """Build a Responses request. Skill selection does not read it."""
    return ResponsesRequest(input="What is Kubernetes?")


def test_configured_paths_are_enabled(mocker: MockerFixture) -> None:
    """Each configured skill path becomes an enabled skill setting."""
    mocker.patch(
        "agent.types.settings.skill.configuration",
        SimpleNamespace(
            skills=SkillsConfiguration(paths=[Path("skills/one"), Path("skills/two")])
        ),
    )

    settings = SkillSettings.from_query_request(_query())
    responses_settings = SkillSettings.from_responses_request(_responses())

    assert settings == [
        SkillSettings(path="skills/one", enabled=True),
        SkillSettings(path="skills/two", enabled=True),
    ]
    assert responses_settings == settings


def test_missing_skills_configuration_yields_no_settings(
    mocker: MockerFixture,
) -> None:
    """Skills that are not configured produce an empty list."""
    mocker.patch(
        "agent.types.settings.skill.configuration",
        SimpleNamespace(skills=None),
    )

    assert SkillSettings.from_query_request(_query()) == []
    assert SkillSettings.from_responses_request(_responses()) == []


def test_agui_request_enables_configured_paths(mocker: MockerFixture) -> None:
    """An AG-UI request enables each configured skill path."""
    mocker.patch(
        "agent.types.settings.skill.configuration",
        SimpleNamespace(
            skills=SkillsConfiguration(paths=[Path("skills/one"), Path("skills/two")])
        ),
    )

    settings = SkillSettings.from_agui_request(AGUIForwardedProps.model_construct())

    assert settings == [
        SkillSettings(path="skills/one", enabled=True),
        SkillSettings(path="skills/two", enabled=True),
    ]


def test_agui_request_without_skills_configuration_yields_no_settings(
    mocker: MockerFixture,
) -> None:
    """Skills that are not configured produce an empty list for AG-UI."""
    mocker.patch(
        "agent.types.settings.skill.configuration",
        SimpleNamespace(skills=None),
    )

    assert SkillSettings.from_agui_request(AGUIForwardedProps.model_construct()) == []
