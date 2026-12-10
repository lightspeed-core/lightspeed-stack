"""Unit tests for the vLLM OAuth2 auth layer."""

# pylint: disable=protected-access

import asyncio
import base64
import logging
from collections.abc import AsyncGenerator, Callable
from typing import Any, Optional
from urllib.parse import parse_qsl

import httpx2
import pytest
from pydantic import SecretStr

import constants
from models.config import VllmOAuthConfiguration
from providers.inference.vllm import auth as auth_module
from providers.inference.vllm.auth import (
    OAuthClientCredentialsAuth,
    _error_detail,
    compute_refresh_delay,
    encode_basic_credentials,
    parse_expires_in,
)

TOKEN_URL = "https://idp.example.com/token"
VLLM_URL = "https://vllm.example.com/v1/models"
AUTH_LOGGER_NAME = "lightspeed_stack.providers.inference.vllm.auth"
_UNSET: Any = object()


class FakeClock:  # pylint: disable=too-few-public-methods
    """Controllable replacement for time.monotonic in the auth module."""

    def __init__(self, now: float = 1000.0) -> None:
        """Start the clock at the given monotonic time."""
        self.now = now

    def __call__(self) -> float:
        """Return the current fake time."""
        return self.now


def oauth_config(**overrides: Any) -> VllmOAuthConfiguration:
    """Return a valid oauth config with optional field overrides."""
    payload: dict[str, Any] = {
        "token_url": TOKEN_URL,
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
    }
    payload.update(overrides)
    return VllmOAuthConfiguration.model_validate(payload)


def token_json(
    *,
    access_token: str = "token-1",
    expires_in: Any = 3600,
) -> httpx2.Response:
    """Build a successful token endpoint response.

    The body follows the RFC 6749 section 5.1 shape, for example
    {"access_token": "token-1", "token_type": "Bearer", "expires_in": 3600}.
    Pass expires_in=_UNSET to leave expires_in out.
    """
    payload: dict[str, Any] = {"access_token": access_token, "token_type": "Bearer"}
    if expires_in is not _UNSET:
        payload["expires_in"] = expires_in
    return httpx2.Response(200, json=payload)


class FakeTokenEndpoint:  # pylint: disable=too-few-public-methods
    """Mock token endpoint that records requests and serves scripted replies.

    Attributes:
        requests: Token requests received, in order.
        first_call: Set when the handler is entered with blocking enabled.

    """

    def __init__(
        self,
        responses: Optional[list[httpx2.Response]] = None,
        error: Optional[Callable[[httpx2.Request], Exception]] = None,
        block: Optional[asyncio.Event] = None,
    ) -> None:
        """Script the responses, an error factory, or a blocking event."""
        self.requests: list[httpx2.Request] = []
        self.responses = responses if responses is not None else [token_json()]
        self.error = error
        self.block = block
        self.first_call = asyncio.Event()

    async def handler(self, request: httpx2.Request) -> httpx2.Response:
        """Record the request and return the next scripted response."""
        self.requests.append(request)
        if self.block is not None:
            self.first_call.set()
            await self.block.wait()
        if self.error is not None:
            raise self.error(request)
        if len(self.responses) > 1:
            return self.responses.pop(0)
        return self.responses[0]


def make_vllm_transport(
    record: list[str],
    status_for_bearer: Callable[[str], int],
) -> httpx2.MockTransport:
    """Build a mock vLLM transport that records each request bearer.

    The auth flow mutates and reuses one Request object across a 401
    retry, so the record stores the bearer string, not the request.
    """

    async def handler(request: httpx2.Request) -> httpx2.Response:
        bearer = request.headers["Authorization"]
        record.append(bearer)
        status = status_for_bearer(bearer)
        if status == 200:
            return httpx2.Response(200, json={"data": []})
        return httpx2.Response(status, json={"error": "unauthorized"})

    return httpx2.MockTransport(handler)


def token_form(request: httpx2.Request) -> dict[str, str]:
    """Decode the recorded token request form body."""
    return dict(parse_qsl(request.content.decode("utf-8")))


@pytest.fixture(name="clock", autouse=True)
def clock_fixture(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """Patch the auth module clock with a controllable fake."""
    fake = FakeClock()
    monkeypatch.setattr(auth_module.time, "monotonic", fake)
    return fake


@pytest.fixture(name="tracked_clients")
async def tracked_clients_fixture() -> AsyncGenerator[list[httpx2.AsyncClient], None]:
    """Collect the clients a test creates so they close at the end."""
    created: list[httpx2.AsyncClient] = []
    yield created
    for client in created:
        await client.aclose()


def build_setup(
    tracked: list[httpx2.AsyncClient],
    config: VllmOAuthConfiguration,
    token_endpoint: FakeTokenEndpoint,
    vllm_record: list[str],
    status_for_bearer: Callable[[str], int],
) -> httpx2.AsyncClient:
    """Build an authenticated client against mock token and vLLM endpoints."""
    auth = OAuthClientCredentialsAuth("vllm-test", config)
    auth._client = httpx2.AsyncClient(
        transport=httpx2.MockTransport(token_endpoint.handler)
    )
    tracked.append(auth._client)
    client = httpx2.AsyncClient(
        auth=auth,
        transport=make_vllm_transport(vllm_record, status_for_bearer),
    )
    tracked.append(client)
    return client


def always_ok(_bearer: str) -> int:
    """Accept any bearer token."""
    return 200


def always_401(_bearer: str) -> int:
    """Reject any bearer token."""
    return 401


# --- Pure helpers ---------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (3600, 3600),
        ("1799", 1799),
        (" 60 ", 60),
        (None, None),
        ("", None),
        ("abc", None),
        (0, None),
        (-5, None),
        (True, None),
        (3.5, None),
    ],
)
def test_parse_expires_in(value: Any, expected: Optional[int]) -> None:
    """parse_expires_in accepts positive ints and numeric strings only."""
    assert parse_expires_in(value) == expected


@pytest.mark.parametrize(
    ("ttl", "expected"),
    [
        (3600, 2700),
        (120, 60),
        (60, 0),
        (30, 0),
    ],
)
def test_compute_refresh_delay(ttl: int, expected: float) -> None:
    """compute_refresh_delay applies the lifetime ratio and leeway seconds."""
    assert compute_refresh_delay(ttl) == expected


def test_encode_basic_credentials_plain() -> None:
    """Plain credentials encode identically to raw Basic auth."""
    encoded = base64.b64encode(b"my-id:my-secret").decode("ascii")
    assert encode_basic_credentials("my-id", "my-secret") == f"Basic {encoded}"


def test_encode_basic_credentials_special_characters() -> None:
    """Credentials with special characters are URL-encoded before base64."""
    encoded = base64.b64encode(b"a+b:c%2Fd").decode("ascii")
    assert encode_basic_credentials("a b", "c/d") == f"Basic {encoded}"


def test_error_detail_reports_class_name_for_empty_message() -> None:
    """An exception with an empty message logs the class name alone."""
    assert _error_detail(httpx2.ConnectError("")) == "ConnectError"


# --- First fetch and caching ----------------------------------------------


@pytest.mark.asyncio
async def test_first_request_fetches_token_and_caches(
    tracked_clients: list[httpx2.AsyncClient],
) -> None:
    """The first request fetches a token and later requests reuse it."""
    token_endpoint = FakeTokenEndpoint()
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, always_ok
    )

    first = await client.get(VLLM_URL)
    second = await client.get(VLLM_URL)

    assert first.status_code == 200
    assert second.status_code == 200
    assert vllm_record[0] == "Bearer token-1"
    assert vllm_record[1] == "Bearer token-1"
    assert len(token_endpoint.requests) == 1


# --- Proactive refresh -----------------------------------------------------


@pytest.mark.asyncio
async def test_no_refresh_before_refresh_at(
    tracked_clients: list[httpx2.AsyncClient], clock: FakeClock
) -> None:
    """A request just before the refresh time reuses the cached token."""
    token_endpoint = FakeTokenEndpoint()
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, always_ok
    )
    await client.get(VLLM_URL)

    clock.now = 3699.9  # token expires at 3700
    await client.get(VLLM_URL)

    assert len(token_endpoint.requests) == 1


@pytest.mark.parametrize(
    "now",
    [3700.0, 4000.0],
    ids=["at-refresh-time", "after-refresh-time"],
)
@pytest.mark.asyncio
async def test_refresh_at_or_after_triggers_fetch(
    tracked_clients: list[httpx2.AsyncClient], clock: FakeClock, now: float
) -> None:
    """A request at or after the refresh time fetches a new token.

    The token is fetched at 1000 with a 3600 second lifetime, so the refresh
    time is 3700 and the token expires at 4600.
    """
    token_endpoint = FakeTokenEndpoint(
        responses=[
            token_json(access_token="token-1"),
            token_json(access_token="token-2"),
        ]
    )
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, always_ok
    )
    await client.get(VLLM_URL)

    clock.now = now
    await client.get(VLLM_URL)

    assert len(token_endpoint.requests) == 2
    assert vllm_record[-1] == "Bearer token-2"


@pytest.mark.asyncio
async def test_missing_expires_in_never_proactively_refreshes(
    tracked_clients: list[httpx2.AsyncClient],
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A token without expires_in is kept and refreshed only on 401."""
    caplog.set_level(logging.DEBUG, logger=AUTH_LOGGER_NAME)
    token_endpoint = FakeTokenEndpoint(
        responses=[token_json(access_token="token-1", expires_in=_UNSET)]
    )
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, always_ok
    )
    await client.get(VLLM_URL)

    clock.now = 10**9  # very large number to simulate a long time passing
    await client.get(VLLM_URL)

    assert len(token_endpoint.requests) == 1
    assert "only on a 401" in caplog.text


@pytest.mark.asyncio
async def test_invalid_expires_in_falls_back_to_401_only(
    tracked_clients: list[httpx2.AsyncClient],
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An invalid expires_in value is treated as absent, plus a warning."""
    caplog.set_level(logging.DEBUG, logger=AUTH_LOGGER_NAME)
    token_endpoint = FakeTokenEndpoint(
        responses=[token_json(access_token="token-1", expires_in="not-a-number")]
    )
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, always_ok
    )
    await client.get(VLLM_URL)

    clock.now = 10**9  # very large number to simulate a long time passing
    await client.get(VLLM_URL)

    assert len(token_endpoint.requests) == 1
    assert "invalid expires_in" in caplog.text
    assert "only on a 401" in caplog.text


# --- Single-flight ---------------------------------------------------------


@pytest.mark.asyncio
async def test_single_flight_shares_one_token_fetch(
    tracked_clients: list[httpx2.AsyncClient],
) -> None:
    """Ten concurrent requests that all need a token share one fetch."""
    release = asyncio.Event()
    token_endpoint = FakeTokenEndpoint(block=release)
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, always_ok
    )

    tasks = [asyncio.create_task(client.get(VLLM_URL)) for _ in range(10)]
    await token_endpoint.first_call.wait()
    await asyncio.sleep(0)
    assert len(token_endpoint.requests) == 1
    release.set()
    responses = await asyncio.gather(*tasks)

    assert all(response.status_code == 200 for response in responses)
    assert len(token_endpoint.requests) == 1
    assert all(bearer == "Bearer token-1" for bearer in vllm_record)


# --- 401 handling ----------------------------------------------------------


@pytest.mark.asyncio
async def test_401_triggers_refresh_and_retry(
    tracked_clients: list[httpx2.AsyncClient],
) -> None:
    """A 401 triggers one refresh and the retry carries the new token."""
    token_endpoint = FakeTokenEndpoint(
        responses=[
            token_json(access_token="token-1"),
            token_json(access_token="token-2"),
        ]
    )
    vllm_record: list[str] = []

    def reject_old_token(bearer: str) -> int:
        return 401 if bearer == "Bearer token-1" else 200

    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, reject_old_token
    )

    response = await client.get(VLLM_URL)

    assert response.status_code == 200
    assert len(vllm_record) == 2
    assert vllm_record[0] == "Bearer token-1"
    assert vllm_record[1] == "Bearer token-2"
    assert len(token_endpoint.requests) == 2


@pytest.mark.asyncio
async def test_second_401_is_returned_to_caller(
    tracked_clients: list[httpx2.AsyncClient],
) -> None:
    """A second 401 after the retry is returned as-is."""
    token_endpoint = FakeTokenEndpoint(
        responses=[
            token_json(access_token="token-1"),
            token_json(access_token="token-2"),
        ]
    )
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, always_401
    )

    response = await client.get(VLLM_URL)

    assert response.status_code == 401
    assert len(vllm_record) == 2
    assert len(token_endpoint.requests) == 2


@pytest.mark.asyncio
async def test_rejected_token_is_dropped_after_failed_401_refresh(
    tracked_clients: list[httpx2.AsyncClient],
) -> None:
    """A failed refresh after a 401 raises, and the rejected token is dropped.

    The first request gets a 401, its refresh fails, and the error reaches
    the caller without a retry. The next request fetches a fresh token
    instead of re-sending the token the vLLM endpoint already rejected.
    """
    token_endpoint = FakeTokenEndpoint(
        responses=[
            token_json(access_token="token-1"),
            httpx2.Response(500, json={"error": "token endpoint down"}),
            token_json(access_token="token-2"),
        ]
    )
    vllm_record: list[str] = []

    def reject_token_1(bearer: str) -> int:
        return 401 if bearer == "Bearer token-1" else 200

    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, reject_token_1
    )

    with pytest.raises(httpx2.RequestError):
        await client.get(VLLM_URL)

    assert vllm_record == ["Bearer token-1"]
    assert len(token_endpoint.requests) == 2

    response = await client.get(VLLM_URL)

    assert response.status_code == 200
    assert vllm_record == ["Bearer token-1", "Bearer token-2"]
    assert len(token_endpoint.requests) == 3


@pytest.mark.asyncio
async def test_401_refresh_reuses_rotated_token_without_fetch(
    tracked_clients: list[httpx2.AsyncClient],
) -> None:
    """A 401 refresh skips fetching when another task rotated the token."""
    token_endpoint = FakeTokenEndpoint()
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, always_ok
    )
    auth = client.auth
    assert isinstance(auth, OAuthClientCredentialsAuth)
    await client.get(VLLM_URL)
    assert len(token_endpoint.requests) == 1

    # Simulate another task rotating the cached token between the 401 and
    # the refresh attempt.
    auth._token = SecretStr("token-2")

    token = await auth._refresh_after_401("token-1")

    assert token == "token-2"
    assert len(token_endpoint.requests) == 1


# --- Token request contents ------------------------------------------------


@pytest.mark.asyncio
async def test_post_body_sends_credentials_in_form(
    tracked_clients: list[httpx2.AsyncClient],
) -> None:
    """post_body puts the credentials in the form and no Basic header."""
    token_endpoint = FakeTokenEndpoint()
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, always_ok
    )
    await client.get(VLLM_URL)

    request = token_endpoint.requests[0]
    assert token_form(request) == {
        "grant_type": constants.DEFAULT_OAUTH_GRANT_TYPE,
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
    }
    assert "Authorization" not in request.headers


@pytest.mark.asyncio
async def test_basic_auth_sends_credentials_in_header(
    tracked_clients: list[httpx2.AsyncClient],
) -> None:
    """basic_auth puts the credentials in the Basic header, not the form."""
    token_endpoint = FakeTokenEndpoint()
    vllm_record: list[str] = []
    config = oauth_config(client_auth_method=constants.OAUTH_CLIENT_AUTH_BASIC_AUTH)
    client = build_setup(
        tracked_clients, config, token_endpoint, vllm_record, always_ok
    )
    await client.get(VLLM_URL)

    request = token_endpoint.requests[0]
    form = token_form(request)
    assert form == {"grant_type": constants.DEFAULT_OAUTH_GRANT_TYPE}
    encoded = base64.b64encode(b"test-client-id:test-client-secret").decode("ascii")
    assert request.headers["Authorization"] == f"Basic {encoded}"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("scope", "inference"),
        ("audience", "https://vllm.example.com"),
        ("resource", "00000000-1111-2222-3333-444444444444"),
    ],
)
@pytest.mark.asyncio
async def test_optional_token_params_sent_only_when_set(
    tracked_clients: list[httpx2.AsyncClient],
    field: str,
    value: str,
) -> None:
    """Each optional token parameter is sent only when configured."""
    token_endpoint = FakeTokenEndpoint()
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients,
        oauth_config(**{field: value}),
        token_endpoint,
        vllm_record,
        always_ok,
    )
    await client.get(VLLM_URL)

    form = token_form(token_endpoint.requests[0])
    assert form == {
        "grant_type": constants.DEFAULT_OAUTH_GRANT_TYPE,
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
        field: value,
    }


@pytest.mark.asyncio
async def test_empty_optional_token_params_not_sent(
    tracked_clients: list[httpx2.AsyncClient],
) -> None:
    """Empty string parameters count as unset and are not sent."""
    token_endpoint = FakeTokenEndpoint()
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients,
        oauth_config(scope="", audience="", resource=""),
        token_endpoint,
        vllm_record,
        always_ok,
    )
    await client.get(VLLM_URL)

    form = token_form(token_endpoint.requests[0])
    assert form == {
        "grant_type": constants.DEFAULT_OAUTH_GRANT_TYPE,
        "client_id": "test-client-id",
        "client_secret": "test-client-secret",
    }


# --- Token response parsing ------------------------------------------------


def token_http_response(
    *, json: Optional[Any] = None, content: Optional[bytes] = None
) -> httpx2.Response:
    """Build a token endpoint response with the token request attached."""
    return httpx2.Response(
        200, json=json, content=content, request=httpx2.Request("POST", TOKEN_URL)
    )


@pytest.mark.parametrize(
    "response",
    [
        token_http_response(content=b"<html>not json</html>"),
        token_http_response(json=[1, 2]),
        token_http_response(json={}),
        token_http_response(json={"access_token": ""}),
        token_http_response(json={"access_token": 123}),
    ],
    ids=[
        "not-json",
        "json-array",
        "empty-object",
        "empty-access-token",
        "non-string-access-token",
    ],
)
def test_parse_token_response_rejects_malformed_responses(
    response: httpx2.Response,
) -> None:
    """Malformed token responses raise DecodingError."""
    auth = OAuthClientCredentialsAuth("vllm-test", oauth_config())
    with pytest.raises(httpx2.DecodingError):
        auth._parse_token_response(response)


@pytest.mark.parametrize(
    ("payload", "expected_ttl"),
    [
        ({"access_token": "token-1", "expires_in": 3600}, 3600),
        ({"access_token": "token-1"}, None),
    ],
    ids=["int-expires-in", "missing-expires-in"],
)
def test_parse_token_response_returns_token_and_ttl(
    payload: dict[str, Any], expected_ttl: Optional[int]
) -> None:
    """The parser returns the token and wires the expires_in lifetime in."""
    auth = OAuthClientCredentialsAuth("vllm-test", oauth_config())
    token, ttl = auth._parse_token_response(token_http_response(json=payload))
    assert token == "token-1"
    assert ttl == expected_ttl


# --- Failure behaviour ------------------------------------------------------


@pytest.mark.asyncio
async def test_malformed_token_response_surfaces_with_request(
    tracked_clients: list[httpx2.AsyncClient],
) -> None:
    """A malformed token response surfaces as DecodingError with a request.

    The request attached to the exception is what the openai SDK needs to
    wrap the error as retryable.
    """
    token_endpoint = FakeTokenEndpoint(responses=[token_http_response(json={})])
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, always_ok
    )

    with pytest.raises(httpx2.DecodingError) as excinfo:
        await client.get(VLLM_URL)

    assert excinfo.value.request is not None


@pytest.mark.asyncio
async def test_token_endpoint_network_error_propagates(
    tracked_clients: list[httpx2.AsyncClient],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A network error from the token endpoint propagates to the caller.

    The error log names the exception class and message so operators see
    the network reason.
    """
    caplog.set_level(logging.DEBUG, logger=AUTH_LOGGER_NAME)
    token_endpoint = FakeTokenEndpoint(
        error=lambda request: httpx2.ConnectError("connection refused", request=request)
    )
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, always_ok
    )

    with pytest.raises(httpx2.ConnectError):
        await client.get(VLLM_URL)

    assert "failed (ConnectError: connection refused)" in caplog.text


@pytest.mark.asyncio
async def test_refresh_failure_with_valid_cache_uses_cached_token(
    tracked_clients: list[httpx2.AsyncClient],
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A failed refresh while the token is valid keeps the cached token.

    The next request retries the refresh, per the no-cooldown rule.
    """
    caplog.set_level(logging.DEBUG, logger=AUTH_LOGGER_NAME)
    token_endpoint = FakeTokenEndpoint(
        responses=[
            token_json(access_token="token-1"),
            httpx2.Response(500, json={"error": "token endpoint down"}),
            token_json(access_token="token-2"),
        ]
    )
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients,
        oauth_config(),
        token_endpoint,
        vllm_record,
        always_ok,
    )
    await client.get(VLLM_URL)

    # In the refresh window. The token is still valid until 4600.
    clock.now = 3700.0
    fallback = await client.get(VLLM_URL)
    assert fallback.status_code == 200
    assert vllm_record[-1] == "Bearer token-1"
    assert len(token_endpoint.requests) == 2
    assert "failed (RequestError: HTTP 500)" in caplog.text

    # The next request retries the refresh and succeeds.
    recovered = await client.get(VLLM_URL)
    assert recovered.status_code == 200
    assert vllm_record[-1] == "Bearer token-2"
    assert len(token_endpoint.requests) == 3


@pytest.mark.asyncio
async def test_token_expired_during_failed_refresh_raises(
    tracked_clients: list[httpx2.AsyncClient],
    clock: FakeClock,
) -> None:
    """A token that expires while a refresh is in flight is not reused.

    The refresh starts inside the refresh window while the cached token
    is still valid. The token endpoint handler then moves the clock past
    expiry before failing, so the fallback must reject the cached token
    and the request must raise.
    """
    token_calls: list[httpx2.Request] = []

    async def advancing_token_handler(request: httpx2.Request) -> httpx2.Response:
        token_calls.append(request)
        if len(token_calls) == 1:
            return token_json(access_token="token-1")
        clock.now = 10_000.0
        return httpx2.Response(500, json={"error": "token endpoint down"})

    auth = OAuthClientCredentialsAuth("vllm-test", oauth_config())
    auth._client = httpx2.AsyncClient(
        transport=httpx2.MockTransport(advancing_token_handler)
    )
    tracked_clients.append(auth._client)
    vllm_record: list[str] = []
    client = httpx2.AsyncClient(
        auth=auth,
        transport=make_vllm_transport(vllm_record, always_ok),
    )
    tracked_clients.append(client)

    await client.get(VLLM_URL)

    # Refresh window opens at 3700. The cached token is valid until 4600.
    clock.now = 3700.0
    with pytest.raises(httpx2.RequestError):
        await client.get(VLLM_URL)

    assert len(token_calls) == 2
    assert len(vllm_record) == 1


@pytest.mark.asyncio
async def test_refresh_failure_after_expiry_raises(
    tracked_clients: list[httpx2.AsyncClient],
    clock: FakeClock,
) -> None:
    """A failed refresh after the token expired raises to the caller."""
    token_endpoint = FakeTokenEndpoint(
        responses=[
            token_json(access_token="token-1", expires_in=120),
            httpx2.Response(500, json={"error": "token endpoint down"}),
        ]
    )
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, always_ok
    )
    await client.get(VLLM_URL)

    # The token expired at 1120 and the refresh window opened at 1060.
    clock.now = 1200.0
    with pytest.raises(httpx2.RequestError) as exc_info:
        await client.get(VLLM_URL)

    # An error status becomes a plain request error, so the OpenAI SDK
    # retries it and wraps it for its callers.
    assert str(exc_info.value) == "HTTP 500"
    assert isinstance(exc_info.value.__cause__, httpx2.HTTPStatusError)


# --- Logging ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_secrets_never_logged(
    tracked_clients: list[httpx2.AsyncClient],
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Tokens and client credentials never appear in log records."""
    caplog.set_level(logging.DEBUG, logger=AUTH_LOGGER_NAME)
    token_endpoint = FakeTokenEndpoint(
        responses=[
            token_json(access_token="secret-access-token-1"),
            httpx2.Response(500, json={"error": "token endpoint down"}),
            token_json(access_token="secret-access-token-2"),
        ]
    )
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients,
        oauth_config(
            client_id="secret-client-id",
            client_secret="secret-client-secret",
        ),
        token_endpoint,
        vllm_record,
        always_ok,
    )

    # Success path, then a failed refresh past expiry, then recovery.
    await client.get(VLLM_URL)
    clock.now = 10_000.0
    with pytest.raises(httpx2.RequestError):
        await client.get(VLLM_URL)
    clock.now = 10_001.0
    await client.get(VLLM_URL)

    assert caplog.text
    for secret in (
        "secret-access-token-1",
        "secret-access-token-2",
        "secret-client-id",
        "secret-client-secret",
        "token endpoint down",
    ):
        assert secret not in caplog.text
