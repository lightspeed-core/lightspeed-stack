"""Integration tests for the /info endpoint."""

import pytest
from fastapi import Request

from app.endpoints.info import info_endpoint_handler
from authentication.interface import AuthTuple
from configuration import AppConfig
from version import __version__


@pytest.mark.asyncio
async def test_info_endpoint_returns_service_information(
    test_config: AppConfig,
    test_request: Request,
    test_auth: AuthTuple,
) -> None:
    """Test that info endpoint returns correct service information.

    This integration test verifies:
    - Endpoint handler integrates with configuration system
    - Configuration values are correctly accessed
    - Real noop authentication is used
    - Response structure matches expected format

    Parameters:
        test_config: Loads real configuration (required for endpoint to access config)
        test_request: FastAPI request
        test_auth: noop authentication tuple

    """
    _ = test_config

    response = await info_endpoint_handler(auth=test_auth, request=test_request)

    assert response.name == "foo bar baz"  # From lightspeed-stack.yaml
    assert response.service_version == __version__
    assert set(response.model_dump()) == {"name", "service_version"}


@pytest.mark.asyncio
async def test_info_endpoint_uses_configuration_values(
    test_config: AppConfig,
    test_request: Request,
    test_auth: AuthTuple,
) -> None:
    """Test that info endpoint correctly uses configuration values.

    This integration test verifies:
    - Configuration is properly loaded and accessible
    - Endpoint reads configuration values correctly
    - Service name from config appears in response

    Parameters:
        test_config: Loads real configuration (required for endpoint to access config)
        test_request: Real FastAPI request
        test_auth: Real noop authentication tuple

    """
    response = await info_endpoint_handler(auth=test_auth, request=test_request)

    assert response.name == test_config.configuration.name
    assert response.name == "foo bar baz"
    assert response.service_version == __version__
