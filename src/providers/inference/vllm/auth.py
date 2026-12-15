"""OAuth2 authentication for vLLM HTTP clients."""

from __future__ import annotations

import asyncio
import base64
import math
import time
from collections.abc import AsyncGenerator
from typing import Final, Optional
from urllib.parse import quote_plus

import httpx2
from pydantic import SecretStr

import constants
from log import get_logger
from models.config import VllmOAuthConfiguration

logger = get_logger(__name__)

TOKEN_REQUEST_TIMEOUT: Final[httpx2.Timeout] = httpx2.Timeout(10.0)
REFRESH_LIFETIME_RATIO: Final[float] = 0.75
# Lower bound for the refresh delay, as a fraction of the token lifetime.
REFRESH_MIN_LIFETIME_RATIO: Final[float] = 0.5
REFRESH_LEEWAY_SECONDS: Final[int] = 60


def parse_expires_in(value: object) -> Optional[int]:
    """Parse the expires_in field of a token response.

    Parameters:
        value: Raw expires_in value from the token response JSON.

    Returns:
        The token lifetime in seconds, or None when the value is absent,
        not a positive integer, or not a numeric string.

    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        try:
            parsed = int(value.strip())
        except ValueError:
            return None
        return parsed if parsed > 0 else None
    return None


def compute_refresh_delay(ttl: int) -> float:
    """Compute how long a fetched token stays fresh.

    The delay is REFRESH_LIFETIME_RATIO of the lifetime, and the refresh
    happens at least REFRESH_LEEWAY_SECONDS before expiry when the
    lifetime allows it. The delay never drops below
    REFRESH_MIN_LIFETIME_RATIO of the lifetime, so even short-lived
    tokens keep a fresh window and requests do not each fetch a new
    token.

    Parameters:
        ttl: Token lifetime in seconds.

    Returns:
        Seconds after a fetch at which the next fetch happens.

    """
    return max(
        min(REFRESH_LIFETIME_RATIO * ttl, ttl - REFRESH_LEEWAY_SECONDS),
        REFRESH_MIN_LIFETIME_RATIO * ttl,
    )


def encode_basic_credentials(client_id: str, client_secret: str) -> str:
    """Build the HTTP Basic Authorization value for the token request.

    Each credential is form-urlencoded before the base64 encoding, per
    RFC 6749 section 2.3.1. For credentials made only of letters, digits,
    and -._~ this equals raw Basic auth.

    Parameters:
        client_id: OAuth2 client ID.
        client_secret: OAuth2 client secret.

    Returns:
        The Authorization header value, such as 'Basic <base64>'.

    """
    credentials = f"{quote_plus(client_id)}:{quote_plus(client_secret)}"
    # b64encode works on bytes, so encode the credentials first. Its output
    # is ASCII bytes, so decode it back to a str for the header value.
    encoded = base64.b64encode(credentials.encode("utf-8")).decode("ascii")
    return f"Basic {encoded}"


def _error_detail(exc: httpx2.HTTPError) -> str:
    """Describe a token request failure for log messages.

    Token request failures are request errors. Their messages carry the
    cause, for example a refused connection or the HTTP status the token
    endpoint returned. A request error is not tied to a response, so the
    message cannot contain a response body.

    Parameters:
        exc: Exception raised by the token request.

    Returns:
        The exception class name and message, or just the class name when
        the message is empty. Never includes a response body.

    """
    message = str(exc)
    if not message:
        return exc.__class__.__name__
    return f"{exc.__class__.__name__}: {message}"


def _url_for_logs(url: str) -> str:
    """Render a URL for log messages without a query, fragment, or userinfo.

    Query strings can carry secrets such as an API gateway subscription
    key, so logs omit them. Requests still go to the full URL. The path
    keeps its original percent-encoding, so an encoded path never breaks
    the rendering.

    Parameters:
        url: The configured token URL.

    Returns:
        The scheme, host, optional port, and encoded path of the URL.

    """
    return str(httpx2.URL(url).copy_with(query=None, fragment=None, userinfo=b""))


class OAuthClientCredentialsAuth(httpx2.Auth):
    """Fetch and refresh OAuth2 bearer tokens for vLLM HTTP requests.

    The first outbound request fetches an access token with the
    client-credentials grant from the configured token endpoint and caches
    it in memory. Later requests reuse the cached token until the refresh
    time computed from expires_in, or until the vLLM endpoint answers with
    a 401. Concurrent requests share a single token fetch through a lock.

    Attributes:
        requires_response_body: The auth flow ignores response bodies.

    """

    requires_response_body = False

    def __init__(self, provider_id: str, config: VllmOAuthConfiguration) -> None:
        """Initialize the auth layer for one vLLM provider.

        Parameters:
            provider_id: Provider id used in log messages.
            config: Validated oauth block of the provider configuration.

        """
        self._provider_id = provider_id
        self._config = config
        self._token: Optional[SecretStr] = None
        self._refresh_at: float = 0.0
        self._expires_at: float = 0.0
        self._lock = asyncio.Lock()
        self._client: httpx2.AsyncClient = httpx2.AsyncClient(
            timeout=TOKEN_REQUEST_TIMEOUT
        )

    @property
    def _token_url_for_logs(self) -> str:
        """Return the token URL for log messages, without its query string."""
        return _url_for_logs(str(self._config.token_url))

    async def async_auth_flow(
        self, request: httpx2.Request
    ) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        """Attach a bearer token and refresh once after a 401.

        Parameters:
            request: Outgoing HTTP request to authenticate.

        Yields:
            The request with an Authorization Bearer header. A 401 response
            triggers one refresh and one retry. A second 401 response is
            returned to the caller as-is.

        """
        token = await self._get_token()
        request.headers["Authorization"] = f"Bearer {token}"
        response = yield request
        if response.status_code == 401:
            token = await self._refresh_after_401(token)
            request.headers["Authorization"] = f"Bearer {token}"
            yield request

    async def _get_token(self) -> str:
        """Return a valid bearer token, fetching or refreshing as needed.

        A request that arrives while a fetch is in progress uses the
        cached token without waiting, as long as that token has not
        expired. Without a cached token, requests wait for the fetch in
        progress and share its result. A failed fetch falls back to the
        cached token only while that token is still valid. The clock is
        read again after the failed fetch, because a fetch can take long
        enough for the token to expire meanwhile.

        Returns:
            A bearer token to send to the vLLM endpoint.

        Raises:
            httpx2.HTTPError: The token endpoint failed and no cached token
                is still valid.

        """
        if self._token is not None and time.monotonic() < self._refresh_at:
            return self._token.get_secret_value()
        if (
            self._lock.locked()
            and self._token is not None
            and time.monotonic() < self._expires_at
        ):
            return self._token.get_secret_value()
        async with self._lock:
            now = time.monotonic()
            if self._token is not None and now < self._refresh_at:
                return self._token.get_secret_value()
            try:
                return await self._fetch_token()
            except httpx2.HTTPError as exc:
                if self._token is not None and time.monotonic() < self._expires_at:
                    logger.warning(
                        "OAuth2 token refresh for provider '%s' from '%s' "
                        "failed (%s). Using the cached token. The next "
                        "request will try to refresh again.",
                        self._provider_id,
                        self._token_url_for_logs,
                        _error_detail(exc),
                    )
                    return self._token.get_secret_value()
                logger.error(
                    "OAuth2 token fetch for provider '%s' from '%s' failed (%s).",
                    self._provider_id,
                    self._token_url_for_logs,
                    _error_detail(exc),
                )
                raise

    async def _refresh_after_401(self, rejected_token: str) -> str:
        """Refresh the token after the vLLM endpoint rejected it.

        A replacement another request installed is reused only while it
        is still valid. An expired replacement is discarded and fetched
        anew, because the vLLM endpoint may have rejected the token for
        being expired. The rejected token is dropped from the cache
        before the fetch, so a failed refresh never falls back to a token
        the vLLM endpoint already rejected. The next request fetches a
        new token.

        Parameters:
            rejected_token: Bearer token the vLLM endpoint rejected.

        Returns:
            A replacement bearer token. When another request already
            replaced the cached token with one that is still valid, that
            token is returned without a new fetch.

        Raises:
            httpx2.HTTPError: The token endpoint failed.

        """
        async with self._lock:
            if (
                self._token is not None
                and self._token.get_secret_value() != rejected_token
                and time.monotonic() < self._expires_at
            ):
                return self._token.get_secret_value()
            self._token = None
            self._refresh_at = 0.0
            self._expires_at = 0.0
            try:
                return await self._fetch_token()
            except httpx2.HTTPError as exc:
                logger.error(
                    "OAuth2 token refresh after 401 for provider '%s' from "
                    "'%s' failed (%s).",
                    self._provider_id,
                    self._token_url_for_logs,
                    _error_detail(exc),
                )
                raise

    async def _fetch_token(self) -> str:
        """Fetch a new access token from the token endpoint.

        Returns:
            The new bearer token. The token and its refresh and expiry
            times are cached on the instance.

        Raises:
            httpx2.RequestError: The token request failed on the network,
                the token endpoint returned an error status, or the
                response has no usable token. A malformed token response
                raises the httpx2.DecodingError subclass.

        """
        data, headers = self._token_request()
        response = await self._client.post(
            str(self._config.token_url), data=data, headers=headers
        )
        try:
            response.raise_for_status()
        except httpx2.HTTPStatusError as exc:
            # The chained status error message repeats the full URL and the
            # redirect location, so the cause is dropped. The status code
            # stays in the message.
            raise httpx2.RequestError(
                f"HTTP {exc.response.status_code}",
                request=exc.request,
            ) from None
        token, ttl = self._parse_token_response(response)
        self._cache_token(token, ttl)
        return token

    def _parse_token_response(
        self, response: httpx2.Response
    ) -> tuple[str, Optional[int]]:
        """Parse the token out of a successful token endpoint response.

        Parameters:
            response: Successful response from the token endpoint.

        Returns:
            The bearer token and its lifetime in seconds, or None for the
            lifetime when the response has no usable expires_in.

        Raises:
            httpx2.DecodingError: The response is not JSON, is not a JSON
                object, or the access_token is missing, empty, contains a
                space, or is not printable ASCII.

        """
        try:
            payload = response.json()
        except ValueError as exc:
            raise httpx2.DecodingError(
                "OAuth2 token response is not JSON",
                request=response.request,
            ) from exc
        if not isinstance(payload, dict):
            raise httpx2.DecodingError(
                "OAuth2 token response is not a JSON object",
                request=response.request,
            )
        token = payload.get("access_token")
        if not isinstance(token, str) or not token:
            raise httpx2.DecodingError(
                "OAuth2 token response has no access_token",
                request=response.request,
            )
        if " " in token or not (token.isascii() and token.isprintable()):
            raise httpx2.DecodingError(
                "OAuth2 token response has an unusable access_token",
                request=response.request,
            )
        raw_expires_in = payload.get("expires_in")
        ttl = parse_expires_in(raw_expires_in)
        if raw_expires_in is not None and ttl is None:
            logger.warning(
                "Token endpoint '%s' for provider '%s' returned an invalid "
                "expires_in value. Refresh will happen only on a 401.",
                self._token_url_for_logs,
                self._provider_id,
            )
        return token, ttl

    def _cache_token(self, token: str, ttl: Optional[int]) -> None:
        """Cache the token and compute its refresh and expiry times.

        A missing lifetime means no proactive refresh. Both times are
        infinite then, and only a 401 triggers a new fetch.

        Parameters:
            token: The bearer token to cache.
            ttl: The token lifetime in seconds, or None when the response
                had no usable expires_in.

        """
        now = time.monotonic()
        self._token = SecretStr(token)
        if ttl is None:
            self._refresh_at = math.inf
            self._expires_at = math.inf
            logger.info(
                "OAuth2 token for provider '%s' fetched from '%s' with no "
                "usable expires_in. Refresh will happen only on a 401.",
                self._provider_id,
                self._token_url_for_logs,
            )
        else:
            delay = compute_refresh_delay(ttl)
            self._refresh_at = now + delay
            self._expires_at = now + ttl
            logger.info(
                "OAuth2 token for provider '%s' fetched from '%s'. Refresh "
                "in %s s. Expires in %s s.",
                self._provider_id,
                self._token_url_for_logs,
                delay,
                ttl,
            )

    def _token_request(self) -> tuple[dict[str, str], dict[str, str]]:
        """Build the form fields and headers for a token request.

        Returns:
            New dicts with the urlencoded form fields and the HTTP headers.
            Credentials go into the form body for post_body and into the
            Authorization header for basic_auth. Optional parameters are
            sent only when set to a non-empty value.

        """
        data: dict[str, str] = {"grant_type": self._config.grant_type}
        if self._config.scope:
            data["scope"] = self._config.scope
        if self._config.audience:
            data["audience"] = self._config.audience
        if self._config.resource:
            data["resource"] = self._config.resource
        headers: dict[str, str] = {"Accept": "application/json"}
        if self._config.client_auth_method == constants.OAUTH_CLIENT_AUTH_BASIC_AUTH:
            headers["Authorization"] = encode_basic_credentials(
                self._config.client_id.get_secret_value(),
                self._config.client_secret.get_secret_value(),
            )
        else:
            data["client_id"] = self._config.client_id.get_secret_value()
            data["client_secret"] = self._config.client_secret.get_secret_value()
        return data, headers
