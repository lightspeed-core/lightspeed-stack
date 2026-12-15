"""Unit tests for the vLLM OAuth2 auth layer."""

# pylint: disable=protected-access

import asyncio
import base64
import logging
import traceback
from collections.abc import AsyncGenerator, Callable
from types import SimpleNamespace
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
    """Patch the auth module clock with a controllable fake.

    Only the auth module's time reference is replaced, so asyncio and
    other libraries keep the real clock.
    """
    fake = FakeClock()
    monkeypatch.setattr(auth_module, "time", SimpleNamespace(monotonic=fake))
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
        (200, 140),
        (100, 50),
        (60, 30),
        (1, 0.5),
    ],
)
def test_compute_refresh_delay(ttl: int, expected: float) -> None:
    """compute_refresh_delay applies the ratio, leeway, and floor rules."""
    assert compute_refresh_delay(ttl) == expected


def test_encode_basic_credentials_special_characters() -> None:
    """Credentials with special characters are URL-encoded before base64."""
    encoded = base64.b64encode(b"a+b:c%2Fd").decode("ascii")
    assert encode_basic_credentials("a b", "c/d") == f"Basic {encoded}"


def test_error_detail_reports_class_name_for_empty_message() -> None:
    """An exception with an empty message logs the class name alone."""
    assert _error_detail(httpx2.ConnectError("")) == "ConnectError"


# --- Proactive refresh -----------------------------------------------------


@pytest.mark.asyncio
async def test_no_refresh_before_refresh_at(
    tracked_clients: list[httpx2.AsyncClient], clock: FakeClock
) -> None:
    """Requests before the refresh time reuse the cached token.

    The first request fetches a token. The second request, just before
    the refresh time, reuses it, so the token endpoint is called once.
    """
    token_endpoint = FakeTokenEndpoint()
    vllm_record: list[str] = []
    client = build_setup(
        tracked_clients, oauth_config(), token_endpoint, vllm_record, always_ok
    )

    first = await client.get(VLLM_URL)

    clock.now = 3699.9  # refresh time is 3700, expiry is 4600
    second = await client.get(VLLM_URL)

    assert first.status_code == 200
    assert second.status_code == 200
    assert vllm_record == ["Bearer token-1", "Bearer token-1"]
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
async def test_valid_cached_token_does_not_wait_for_refresh(
    tracked_clients: list[httpx2.AsyncClient],
    clock: FakeClock,
) -> None:
    """A valid cached token is used while a refresh is in progress.

    Request A starts a refresh whose token fetch blocks on the token
    endpoint. Request B, inside the refresh window with the token still
    valid, completes on the cached token without waiting and without a
    new token request. When A's fetch completes, A sends the new token.
    """
    release = asyncio.Event()
    entered = asyncio.Event()
    token_calls: list[httpx2.Request] = []

    async def blocking_token_handler(request: httpx2.Request) -> httpx2.Response:
        token_calls.append(request)
        if len(token_calls) == 1:
            return token_json(access_token="token-1")
        entered.set()
        await release.wait()
        return token_json(access_token="token-2")

    auth = OAuthClientCredentialsAuth("vllm-test", oauth_config())
    auth._client = httpx2.AsyncClient(
        transport=httpx2.MockTransport(blocking_token_handler)
    )
    tracked_clients.append(auth._client)
    vllm_record: list[str] = []
    client = httpx2.AsyncClient(
        auth=auth,
        transport=make_vllm_transport(vllm_record, always_ok),
    )
    tracked_clients.append(client)
    await client.get(VLLM_URL)

    # Refresh window opens at 3700. The token is still valid until 4600.
    clock.now = 3700.0
    request_a = asyncio.create_task(client.get(VLLM_URL))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        assert auth._lock.locked()
        response_b = await asyncio.wait_for(client.get(VLLM_URL), timeout=5)
        assert response_b.status_code == 200
        assert vllm_record[-1] == "Bearer token-1"
        assert len(token_calls) == 2
    finally:
        release.set()
        response_a = await asyncio.wait_for(request_a, timeout=5)
    assert response_a.status_code == 200
    assert vllm_record[-1] == "Bearer token-2"
    assert len(token_calls) == 2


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


@pytest.mark.parametrize(
    ("replacement_expires_at", "expected_token", "expected_token_calls"),
    [
        (2000.0, "token-2", 1),
        (999.0, "token-3", 2),
    ],
    ids=["fresh-replacement", "expired-replacement"],
)
@pytest.mark.asyncio
async def test_401_refresh_reuses_only_a_valid_rotated_token(
    tracked_clients: list[httpx2.AsyncClient],
    replacement_expires_at: float,
    expected_token: str,
    expected_token_calls: int,
) -> None:
    """A 401 refresh reuses a rotated token only while it is still valid.

    Another task rotated the cached token between the 401 and the refresh
    attempt. A still valid replacement is returned without a new fetch.
    An expired replacement is discarded and fetched anew, because the
    vLLM endpoint may have rejected the token for being expired.
    """
    token_endpoint = FakeTokenEndpoint(
        responses=[
            token_json(access_token="token-1"),
            token_json(access_token="token-3"),
        ]
    )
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
    auth._expires_at = replacement_expires_at

    token = await auth._refresh_after_401("token-1")

    assert token == expected_token
    assert len(token_endpoint.requests) == expected_token_calls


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
        ("scope", "openid inference"),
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
    ("response", "message"),
    [
        (token_http_response(content=b"<html>not json</html>"), None),
        (token_http_response(json=[1, 2]), None),
        (token_http_response(json={"access_token": ""}), None),
        (token_http_response(json={"access_token": 123}), None),
        (
            token_http_response(json={"access_token": "tökën-1"}),
            r"^OAuth2 token response has an unusable access_token$",
        ),
        (
            token_http_response(json={"access_token": "token 1"}),
            r"^OAuth2 token response has an unusable access_token$",
        ),
    ],
    ids=[
        "not-json",
        "json-array",
        "empty-access-token",
        "non-string-access-token",
        "non-ascii-token",
        "token-with-space",
    ],
)
def test_parse_token_response_rejects_malformed_responses(
    response: httpx2.Response,
    message: Optional[str],
) -> None:
    """Malformed token responses raise DecodingError.

    For an unusable token, the message is fixed and anchored, so it never
    echoes the token value.
    """
    auth = OAuthClientCredentialsAuth("vllm-test", oauth_config())
    with pytest.raises(httpx2.DecodingError, match=message):
        auth._parse_token_response(response)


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
    and the request must raise. The raised error keeps a short message
    and drops the status error, whose message repeats the full URL.
    """
    token_calls: list[httpx2.Request] = []

    async def advancing_token_handler(request: httpx2.Request) -> httpx2.Response:
        token_calls.append(request)
        if len(token_calls) == 1:
            return token_json(access_token="token-1", expires_in=120)
        clock.now = 1120.0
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

    # Fetched at 1000 with a 120 second lifetime, so the refresh window
    # opens at 1060 and the token expires at 1120.
    clock.now = 1060.0
    with pytest.raises(httpx2.RequestError) as exc_info:
        await client.get(VLLM_URL)

    assert len(token_calls) == 2
    assert len(vllm_record) == 1
    assert str(exc_info.value) == "HTTP 500"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__


# --- Logging ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_secrets_never_logged(
    tracked_clients: list[httpx2.AsyncClient],
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Tokens, credentials, and URL query secrets never appear in logs.

    The token request still goes to the full URL including the query
    string. The logs name the token endpoint without the query. The
    exception raised for the failed refresh stays clean as well, because
    the OpenAI SDK renders it when it retries and fails.
    """
    caplog.set_level(logging.DEBUG, logger=AUTH_LOGGER_NAME)
    # The encoded question mark in the path must not break log rendering.
    query_url = "https://idp.example.com/oauth%3Ftoken?subscription-key=QUERY-SECRET"
    redacted_url = "https://idp.example.com/oauth%3Ftoken"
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
            token_url=query_url,
            client_id="secret-client-id",
            client_secret="secret-client-secret",
        ),
        token_endpoint,
        vllm_record,
        always_ok,
    )

    # Success path, then a failed refresh past expiry, then recovery.
    await client.get(VLLM_URL)
    assert len(token_endpoint.requests) == 1
    assert str(token_endpoint.requests[0].url) == query_url
    clock.now = 10_000.0
    with pytest.raises(httpx2.RequestError) as exc_info:
        await client.get(VLLM_URL)
    clock.now = 10_001.0
    await client.get(VLLM_URL)

    secrets = (
        "secret-access-token-1",
        "secret-access-token-2",
        "secret-client-id",
        "secret-client-secret",
        "token endpoint down",
        "QUERY-SECRET",
    )
    # The httpx2 request-line logger prints the full URL for every request,
    # which this change cannot reach, so the check reads only the records
    # from the auth module's own logger.
    auth_text = "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name == AUTH_LOGGER_NAME
    )
    assert auth_text
    assert redacted_url in auth_text
    for secret in secrets:
        assert secret not in auth_text

    rendered = "".join(traceback.format_exception(exc_info.value))
    for secret in secrets:
        assert secret not in rendered
