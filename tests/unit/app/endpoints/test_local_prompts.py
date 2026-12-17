"""Unit tests for the local_prompts REST API handlers (not mounted yet)."""

from typing import Any

import pytest
from fastapi import Request
from pytest_mock import MockerFixture

from app.endpoints.local_prompts import (
    create_prompt_handler,
    delete_prompt_handler,
    get_prompt_handler,
    list_prompts_handler,
    update_prompt_handler,
)
from authentication.interface import AuthTuple
from models.api.requests import PromptCreateRequest, PromptUpdateRequest
from models.api.responses.successful import PromptDeleteResponse
from prompts.exceptions import InvalidPromptIdError, PromptNotFoundError
from prompts.models import PromptVersion
from tests.unit.utils.auth_helpers import mock_authorization_resolvers

MOCK_AUTH: AuthTuple = ("mock_user_id", "mock_username", False, "mock_token")
VALID_PMPT_ID = "pmpt_5c76d7f7c633ef97477adeb2f642150d8d08e8a6526e9909"
VALID_PMPT_ID_B = "pmpt_111111111111111111111111111111111111111111111111"
INVALID_PMPT_ID = "not_a_prompt_id"


@pytest.fixture(autouse=True)
def _configure_prompts_handlers(mocker: MockerFixture) -> None:
    """Allow route entry and skip configuration checks for handler tests."""
    mock_authorization_resolvers(mocker)
    mocker.patch("app.endpoints.local_prompts.check_configuration_loaded")


@pytest.fixture(name="prompts_http_request")
def prompts_http_request_fixture() -> Request:
    """Minimal ASGI Request; Authorization matches MOCK_AUTH token."""
    return Request(
        scope={
            "type": "http",
            "headers": [(b"authorization", b"Bearer mock_token")],
        }
    )


def _sample_version(**overrides: Any) -> PromptVersion:
    """Stored prompt version used by create/get/update handler tests."""
    sample: dict[str, Any] = {
        "prompt_id": VALID_PMPT_ID,
        "version": 1,
        "is_default": True,
        "prompt": "Hi {{n}}",
        "variables": ["n"],
    }
    sample.update(overrides)
    return PromptVersion(**sample)


@pytest.mark.asyncio
async def test_create_prompt_success(
    mocker: MockerFixture,
    prompts_http_request: Request,
) -> None:
    """create_prompt_handler stores the template and returns the new resource."""
    create_mock = mocker.patch(
        "app.endpoints.local_prompts.create_prompt",
        return_value=_sample_version(),
    )

    result = await create_prompt_handler(
        request=prompts_http_request,
        auth=MOCK_AUTH,
        body=PromptCreateRequest(prompt="Hi {{n}}", variables=["n"]),
    )

    assert result.prompt_id == VALID_PMPT_ID
    assert result.version == 1
    assert result.is_default is True
    assert result.prompt == "Hi {{n}}"
    assert result.variables == ["n"]
    create_mock.assert_called_once_with("Hi {{n}}", ["n"], "mock_user_id")


@pytest.mark.asyncio
async def test_list_prompts_success(
    mocker: MockerFixture,
    prompts_http_request: Request,
) -> None:
    """list_prompts_handler maps default versions like the OGX list API."""
    list_mock = mocker.patch(
        "app.endpoints.local_prompts.list_prompts",
        return_value=[
            _sample_version(
                prompt_id=VALID_PMPT_ID,
                prompt="Summarize: {{text}}",
                variables=["text"],
            ),
            _sample_version(
                prompt_id=VALID_PMPT_ID_B,
                version=2,
                prompt="Hi",
                variables=[],
            ),
        ],
    )

    result = await list_prompts_handler(request=prompts_http_request, auth=MOCK_AUTH)

    assert len(result.data) == 2
    assert result.data[0].prompt_id == VALID_PMPT_ID
    assert result.data[0].prompt == "Summarize: {{text}}"
    assert result.data[0].variables == ["text"]
    assert result.data[0].is_default is True
    assert result.data[1].prompt_id == VALID_PMPT_ID_B
    assert result.data[1].version == 2
    list_mock.assert_called_once_with()


@pytest.mark.asyncio
async def test_get_prompt_success(
    mocker: MockerFixture,
    prompts_http_request: Request,
) -> None:
    """get_prompt_handler loads the requested version."""
    get_mock = mocker.patch(
        "app.endpoints.local_prompts.get_prompt",
        return_value=_sample_version(version=2, is_default=False),
    )

    result = await get_prompt_handler(
        request=prompts_http_request,
        prompt_id=VALID_PMPT_ID,
        auth=MOCK_AUTH,
        version=2,
    )

    assert result.version == 2
    assert result.is_default is False
    assert result.prompt == "Hi {{n}}"
    get_mock.assert_called_once_with(VALID_PMPT_ID, 2)


@pytest.mark.asyncio
async def test_get_prompt_explicit_default_version(
    mocker: MockerFixture,
    prompts_http_request: Request,
) -> None:
    """GET with an explicit default version reports the stored default status."""
    get_mock = mocker.patch(
        "app.endpoints.local_prompts.get_prompt",
        return_value=_sample_version(version=1, is_default=True),
    )

    result = await get_prompt_handler(
        request=prompts_http_request,
        prompt_id=VALID_PMPT_ID,
        auth=MOCK_AUTH,
        version=1,
    )

    assert result.version == 1
    assert result.is_default is True
    get_mock.assert_called_once_with(VALID_PMPT_ID, 1)


@pytest.mark.asyncio
async def test_get_prompt_not_found_falls_through(
    mocker: MockerFixture,
    prompts_http_request: Request,
) -> None:
    """get_prompt_handler lets PromptNotFoundError reach the unified handler."""
    mocker.patch(
        "app.endpoints.local_prompts.get_prompt",
        side_effect=PromptNotFoundError(VALID_PMPT_ID),
    )

    with pytest.raises(PromptNotFoundError):
        await get_prompt_handler(
            request=prompts_http_request,
            prompt_id=VALID_PMPT_ID,
            auth=MOCK_AUTH,
        )


@pytest.mark.asyncio
async def test_get_prompt_invalid_id(
    mocker: MockerFixture,
    prompts_http_request: Request,
) -> None:
    """get_prompt_handler rejects an invalid prompt id before loading."""
    get_mock = mocker.patch("app.endpoints.local_prompts.get_prompt")

    with pytest.raises(InvalidPromptIdError):
        await get_prompt_handler(
            request=prompts_http_request,
            prompt_id=INVALID_PMPT_ID,
            auth=MOCK_AUTH,
        )

    get_mock.assert_not_called()


@pytest.mark.asyncio
async def test_update_prompt_success(
    mocker: MockerFixture,
    prompts_http_request: Request,
) -> None:
    """update_prompt_handler creates a new version and can mark it default."""
    update_mock = mocker.patch(
        "app.endpoints.local_prompts.update_prompt",
        return_value=_sample_version(
            version=2, prompt="new", variables=[], is_default=True
        ),
    )

    result = await update_prompt_handler(
        request=prompts_http_request,
        prompt_id=VALID_PMPT_ID,
        auth=MOCK_AUTH,
        body=PromptUpdateRequest(
            prompt="new", version=1, set_as_default=True, variables=None
        ),
    )

    assert result.version == 2
    assert result.is_default is True
    assert result.prompt == "new"
    update_mock.assert_called_once_with(VALID_PMPT_ID, "new", [], 1, True)


@pytest.mark.asyncio
async def test_delete_prompt_success(
    mocker: MockerFixture,
    prompts_http_request: Request,
) -> None:
    """delete_prompt_handler deletes the prompt and returns deleted=True."""
    delete_mock = mocker.patch(
        "app.endpoints.local_prompts.delete_prompt", return_value=True
    )

    result = await delete_prompt_handler(
        request=prompts_http_request,
        prompt_id=VALID_PMPT_ID,
        auth=MOCK_AUTH,
    )

    assert isinstance(result, PromptDeleteResponse)
    assert result.deleted is True
    assert result.prompt_id == VALID_PMPT_ID
    delete_mock.assert_called_once_with(VALID_PMPT_ID)


@pytest.mark.asyncio
async def test_delete_prompt_not_found(
    mocker: MockerFixture,
    prompts_http_request: Request,
) -> None:
    """delete_prompt_handler returns deleted=False when the prompt is missing."""
    mocker.patch("app.endpoints.local_prompts.delete_prompt", return_value=False)

    result = await delete_prompt_handler(
        request=prompts_http_request,
        prompt_id=VALID_PMPT_ID,
        auth=MOCK_AUTH,
    )

    assert result.deleted is False
    assert result.prompt_id == VALID_PMPT_ID
