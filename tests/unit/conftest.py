"""Shared pytest fixtures for unit tests."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any, Optional

import httpx
import pytest
from ogx_client import AsyncOgxClient
from ogx_client.models.list_models_v1_models_get200_response import (
    ListModelsV1ModelsGet200Response,
)
from ogx_client.models.open_ai_list_models_response import OpenAIListModelsResponse
from ogx_client.models.open_ai_model import OpenAIModel
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from pytest_mock import AsyncMockType, MockerFixture

from configuration import AppConfig
from constants import DEFAULT_LOGGER_NAME
from conversations.agent_history.service import AgentHistoryService
from models.common.responses.responses_api_params import ResponsesApiParams
from models.config import (
    AgentStepPersistenceSqliteConfiguration,
    ShieldConfiguration,
    SkillsConfiguration,
    SQLiteDatabaseConfiguration,
)

# Faiss and Docling each link a copy of libomp. The next Faiss search aborts
# unless this is set before either library is imported.
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

type AgentFixtures = Generator[
    tuple[
        AsyncMockType,
        AsyncMockType,
    ],
    None,
    None,
]


def make_openai_model(
    *,
    model_id: str = "provider/model",
    provider_id: str = "provider",
    model_type: str = "llm",
    provider_resource_id: Optional[str] = None,
    **extra_metadata: Any,
) -> OpenAIModel:
    """Build an ``OpenAIModel`` for ``client.openai.list()`` mocks."""
    custom_metadata: dict[str, Any] = {
        "provider_id": provider_id,
        "model_type": model_type,
        "provider_resource_id": provider_resource_id or model_id,
        **extra_metadata,
    }
    return OpenAIModel.model_construct(
        id=model_id,
        created=0,
        owned_by="test",
        object="model",
        custom_metadata=custom_metadata,
    )


def make_openai_models_list_response(
    *models: OpenAIModel,
) -> ListModelsV1ModelsGet200Response:
    """Build a ``client.openai.list()`` response in the OpenAI OneOf shape."""
    return ListModelsV1ModelsGet200Response(
        OpenAIListModelsResponse.model_construct(data=list(models))
    )


_DEFAULT_OGX_MOCK_APIS = ("responses", "items", "openai", "conversations")


def attach_mock_ogx_api_clients(
    mocker: MockerFixture,
    client: Any,
    *api_names: str,
) -> Any:
    """Attach nested API mocks for ``spec=AsyncOgxClient`` clients.

    ``AsyncOgxClient`` creates sub-APIs in ``__init__``, so they are instance
    attributes rather than class attributes. A spec mock blocks access to them
    unless they are attached explicitly.
    """
    for name in api_names or _DEFAULT_OGX_MOCK_APIS:
        setattr(client, name, mocker.AsyncMock())
    return client


def mock_async_ogx_client(
    mocker: MockerFixture,
    *api_names: str,
) -> AsyncMockType:
    """Create a spec'd ``AsyncOgxClient`` mock with nested API clients attached."""
    client = mocker.AsyncMock(spec=AsyncOgxClient)
    attach_mock_ogx_api_clients(mocker, client, *api_names)
    return client


def attach_mock_api_client(
    mocker: MockerFixture,
    client: Any,
    *,
    default_headers: Optional[dict[str, str]] = None,
    async_http_client: Optional[httpx.AsyncClient] = None,
) -> Any:
    """Attach ``api_client`` with headers and async httpx client to a mock OGX client."""
    api_client = mocker.Mock()
    api_client.default_headers = default_headers if default_headers is not None else {}
    api_client.async_client = (
        async_http_client
        if async_http_client is not None
        else mocker.Mock(spec=httpx.AsyncClient)
    )
    client.api_client = api_client
    return api_client


@pytest.fixture(autouse=True)
def otel_anonymization_secret() -> Generator[None, None, None]:
    """Set OTEL_ANONYMIZATION_SECRET for all unit tests.

    This fixture ensures that the OTEL anonymization secret is available
    for any code that uses OpenTelemetry tracing during unit tests.
    """
    original_value = os.environ.get("OTEL_ANONYMIZATION_SECRET")
    os.environ["OTEL_ANONYMIZATION_SECRET"] = (
        "unit-test-secret-do-not-use-in-production"
    )

    yield

    # Restore original value or remove if it wasn't set
    if original_value is None:
        os.environ.pop("OTEL_ANONYMIZATION_SECRET", None)
    else:
        os.environ["OTEL_ANONYMIZATION_SECRET"] = original_value


@pytest.fixture(name="otel")
def otel_fixture() -> Generator[tuple[Any, InMemorySpanExporter], None, None]:
    """Provide an isolated tracer and exporter for OTEL tests."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("unit-test-tracer")
    yield tracer, exporter
    exporter.clear()
    provider.shutdown()


@pytest.fixture(autouse=True)
def reset_logging_state() -> Generator[None, None, None]:
    """Reset logging state before and after each test.

    Module-level calls to setup_logging() (such as from importing lightspeed_stack)
    set propagate=False on the application logger, which prevents caplog from
    capturing log records.

    This fixture ensures propagation is enabled during tests and restores the
    original logger state afterward. It also clears the setup_logging lru_cache
    so tests that call setup_logging() get a fresh configuration.
    """
    logger = logging.getLogger(DEFAULT_LOGGER_NAME)
    original_propagate = logger.propagate
    original_handlers = logger.handlers[:]
    original_level = logger.level
    logger.propagate = True

    yield

    logger.propagate = original_propagate
    logger.handlers = original_handlers
    logger.level = original_level


@pytest.fixture(name="prepare_agent_mocks", scope="function")
def prepare_agent_mocks_fixture(
    mocker: MockerFixture,
) -> AgentFixtures:
    """Prepare for mock for the LLM agent.

    Provides common mocks for AsyncOgxClient and AsyncAgent
    with proper agent_id setup to avoid initialization errors.

    Yields:
        tuple: (mock_client, mock_agent) — two AsyncMock objects
        representing the client and the agent.

    """
    mock_client = mocker.AsyncMock()
    mock_agent = mocker.AsyncMock()

    # Set up agent_id property to avoid "Agent ID not initialized" error
    mock_agent._agent_id = "test_agent_id"  # pylint: disable=protected-access
    mock_agent.agent_id = "test_agent_id"

    # Set up create_turn mock structure for query endpoints that need it
    mock_agent.create_turn.return_value.steps = []

    yield mock_client, mock_agent


@pytest.fixture(name="minimal_config")
def minimal_config_fixture() -> AppConfig:
    """Create a minimal AppConfig with only required fields.

    This fixture provides a minimal valid configuration that can be used
    in tests that don't need specific configuration values. It includes
    only the required fields to avoid unnecessary instantiation.

    Returns:
        AppConfig: A minimal AppConfig instance with required fields only.

    """
    cfg = AppConfig()
    cfg.init_from_dict(
        {
            "name": "test",
            "service": {"host": "localhost", "port": 8080},
            "ogx": {
                "api_key": "test-key",
                "url": "http://test.com:1234",
                "use_as_library_client": False,
            },
            "user_data_collection": {},
            "authentication": {"module": "noop"},
            "authorization": {"access_rules": []},
        }
    )
    return cfg


@pytest.fixture(name="mock_client")
def mock_client_fixture(  # pylint: disable=protected-access
    mocker: MockerFixture,
) -> AsyncOgxClient:
    """Remote OGX client mock for build_agent tests."""
    client = mocker.Mock(spec=AsyncOgxClient)
    client.base_url = "http://localhost:8321"
    client.api_key = "test-key"
    attach_mock_ogx_api_clients(mocker, client)
    attach_mock_api_client(mocker, client)
    return client


@pytest.fixture(name="mock_params")
def mock_params_fixture() -> ResponsesApiParams:
    """Minimal ResponsesApiParams for build_agent and similar utils tests."""
    return ResponsesApiParams(
        model="provider/my-model",
        input="test",
        conversation="conv-test",
        instructions="Be helpful.",
        store=False,
        stream=False,
    )


@pytest.fixture(name="mock_skills_configuration")
def mock_skills_configuration_fixture(tmp_path: Path) -> SkillsConfiguration:
    """Filesystem-backed SkillsConfiguration with a single test skill."""
    skills_root = tmp_path / "skills"
    skill_dir = skills_root / "test-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: test-skill\ndescription: Test skill.\n---\n\nDo the thing.\n",
        encoding="utf-8",
    )
    return SkillsConfiguration(paths=[skills_root])


@pytest.fixture(name="make_agent_config")
def make_agent_config_fixture(
    mocker: MockerFixture,
) -> Callable[..., AppConfig]:
    """Return a factory building a duck-typed AppConfig stand-in for build_agent.

    build_agent reads config.skills and config.shields from the object it receives.
    Step persistence is initialized on ``AgentHistoryService``.
    """

    def _make(
        skills: Optional[SkillsConfiguration] = None,
        shields: Optional[list[ShieldConfiguration]] = None,
    ) -> AppConfig:
        AgentHistoryService().clear_store()
        AgentHistoryService().initialize(
            AgentStepPersistenceSqliteConfiguration(
                sqlite=SQLiteDatabaseConfiguration(db_path=":memory:"),
            )
        )
        config = mocker.Mock()
        config.skills = skills
        config.shields = shields or []
        return config

    return _make
