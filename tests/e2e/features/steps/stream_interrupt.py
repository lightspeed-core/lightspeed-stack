"""Behave steps for POST /v1/streaming_query/interrupt."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Literal

import requests
from behave import (
    given,
    then,
    when,
)  # pyright: ignore[reportAttributeAccessIssue]
from behave.runner import Context

from tests.e2e.features.steps.llm_query_response import (
    DEFAULT_LLM_TIMEOUT,
    _parse_streaming_response,
)
from tests.e2e.utils.utils import replace_placeholders, request_with_transient_retry

AuthRole = Literal["stream_owner", "interrupt_caller"]

# Keep in sync with production strings (e2e steps avoid src imports).
_USER_STOP_INDICATOR = "Response stopped by the user."


@dataclass
class _ActiveStreamingQuery:
    """Background consumer for one in-flight POST /streaming_query."""

    http_status: int | None = None
    body_lines: list[str] = field(default_factory=list)
    request_id: str | None = None
    first_token_seen: threading.Event = field(default_factory=threading.Event)
    finished: threading.Event = field(default_factory=threading.Event)
    worker_error: BaseException | None = None
    thread: threading.Thread | None = None

    @property
    def body_text(self) -> str:
        """Full SSE body read so far or through completion."""
        return "".join(self.body_lines)


def _url(context: Context, *parts: str) -> str:
    path = "/".join(parts).replace("//", "/")
    if not path.startswith("/"):
        path = f"{context.api_prefix}/{path}".replace("//", "/")
    return f"http://{context.hostname}:{context.port}{path}"


def _auth_params(context: Context, role: AuthRole | None) -> dict[str, str] | None:
    """Noop-auth ``user_id`` query param when a scenario sets owner or caller ids."""
    if role is None:
        return None
    attr = (
        "stream_owner_user_id" if role == "stream_owner" else "interrupt_caller_user_id"
    )
    user_id = getattr(context, attr, None)
    return {"user_id": user_id} if user_id else None


def _active_stream(context: Context) -> _ActiveStreamingQuery:
    session = getattr(context, "active_streaming_query", None)
    assert isinstance(session, _ActiveStreamingQuery), "Start a streaming query first"
    return session


def _consume_streaming_query(
    context: Context,
    payload: dict[str, Any],
    session: _ActiveStreamingQuery,
) -> None:
    try:
        response = request_with_transient_retry(
            method="POST",
            url=_url(context, "streaming_query"),
            json=payload,
            headers=context.auth_headers,
            params=_auth_params(context, "stream_owner"),
            timeout=DEFAULT_LLM_TIMEOUT,
            stream=True,
        )
        session.http_status = response.status_code
        for raw_line in response.iter_lines(decode_unicode=True):
            if raw_line is None:
                continue
            line = str(raw_line)
            session.body_lines.append(line + "\n")
            if not line.startswith("data: "):
                continue
            try:
                event_payload = json.loads(line[6:])
            except json.JSONDecodeError:
                continue
            event = event_payload.get("event")
            if event == "start":
                session.request_id = event_payload["data"]["request_id"]
            elif event == "token" and not session.first_token_seen.is_set():
                session.first_token_seen.set()
    except requests.exceptions.ChunkedEncodingError:
        pass
    except BaseException as exc:  # noqa: BLE001
        session.worker_error = exc
    finally:
        session.finished.set()


def _post_interrupt(
    context: Context,
    request_id: str,
    *,
    as_owner: bool,
    authorized: bool,
) -> None:
    role: AuthRole | None = "stream_owner" if as_owner else "interrupt_caller"
    if not authorized:
        role = None
    elif as_owner and not getattr(context, "stream_owner_user_id", None):
        role = None
    elif not as_owner and not getattr(context, "interrupt_caller_user_id", None):
        role = None

    context.interrupt_response = request_with_transient_retry(
        method="POST",
        url=_url(context, "streaming_query", "interrupt"),
        json={"request_id": request_id},
        headers=context.auth_headers if authorized else {},
        params=_auth_params(context, role),
        timeout=30,
    )
    context.response = context.interrupt_response
    context.use_streaming_response_data = False


@given('The streaming query runs as user "{user_id}"')
def set_stream_owner_user(context: Context, user_id: str) -> None:
    """Set noop auth user_id for the streaming POST."""
    context.stream_owner_user_id = user_id


@given('The interrupt caller is user "{user_id}"')
def set_interrupt_caller_user(context: Context, user_id: str) -> None:
    """Set noop auth user_id for interrupt POST (non-owner scenarios)."""
    context.interrupt_caller_user_id = user_id


@when("I start an authorized streaming query without waiting for completion")
def start_streaming_query_background(context: Context) -> None:
    """POST /streaming_query and read the body on a background thread."""
    payload = json.loads(replace_placeholders(context, context.text or "{}"))
    session = _ActiveStreamingQuery()
    context.active_streaming_query = session
    session.thread = threading.Thread(
        target=_consume_streaming_query,
        args=(context, payload, session),
        daemon=True,
    )
    session.thread.start()


@when("I wait until the streaming query has emitted the first token")
def wait_for_stream_first_token(context: Context) -> None:
    """Block until the background stream reports a token or the consumer exits."""
    session = _active_stream(context)
    deadline = time.monotonic() + DEFAULT_LLM_TIMEOUT
    while not session.first_token_seen.is_set():
        if session.finished.is_set():
            if session.worker_error is not None:
                raise session.worker_error
            raise AssertionError(
                "Streaming query finished before emitting the first token "
                f"(http_status={session.http_status})"
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError("Timed out waiting for first streaming token")
        session.first_token_seen.wait(timeout=min(1.0, remaining))
    assert session.request_id is not None, "Start event missing request_id"


@when("I wait until the streaming query finishes")
def wait_for_stream_finish(context: Context) -> None:
    """Wait for the background streaming consumer to exit."""
    session = _active_stream(context)
    assert session.finished.wait(
        timeout=DEFAULT_LLM_TIMEOUT
    ), "Timed out waiting for streaming query to finish"
    if session.thread is not None:
        session.thread.join(timeout=5)
    if session.worker_error is not None:
        raise session.worker_error

    body = session.body_text
    context.response = requests.Response()
    context.response.status_code = session.http_status or 0
    context.response._content = body.encode("utf-8")
    context.response_data = _parse_streaming_response(body)
    context._response_data_source = context.response
    context.use_streaming_response_data = True


@when("I interrupt the active streaming query with authorization")
def interrupt_active_stream(context: Context) -> None:
    """Call interrupt using request_id from the in-flight stream (caller role)."""
    session = _active_stream(context)
    assert session.request_id is not None
    _post_interrupt(context, session.request_id, as_owner=False, authorized=True)


@when("I interrupt the active streaming query with authorization as the stream owner")
def interrupt_active_stream_as_owner(context: Context) -> None:
    """Interrupt using the stream owner user_id (cleanup after forbidden attempt)."""
    session = _active_stream(context)
    assert session.request_id is not None
    _post_interrupt(context, session.request_id, as_owner=True, authorized=True)


@when(
    'I interrupt streaming query with request_id "{request_id}" without authorization'
)
def interrupt_without_authorization(context: Context, request_id: str) -> None:
    """POST interrupt with no Authorization header."""
    _post_interrupt(context, request_id, as_owner=False, authorized=False)


def _interrupt_body(context: Context) -> dict[str, Any]:
    response = getattr(context, "interrupt_response", None)
    assert response is not None, "Interrupt request was not sent"
    return response.json()


@then("The streaming interrupt response field interrupted is {expected}")
def check_interrupt_field(context: Context, expected: str) -> None:
    """Assert the JSON ``interrupted`` flag on the interrupt response."""
    body = _interrupt_body(context)
    want = expected.lower() == "true"
    assert body.get("interrupted") is want, f"Expected interrupted={want}, got {body!r}"


@then('The streaming interrupt response message is "{message}"')
def check_interrupt_message(context: Context, message: str) -> None:
    """Assert the human-readable ``message`` field on the interrupt JSON body."""
    body = _interrupt_body(context)
    assert body.get("message") == message, f"Expected message {message!r}, got {body!r}"


@then(
    "The streamed response ended with an interrupted event and no end or error events"
)
def streamed_response_interrupt_succeeded(context: Context) -> None:
    """Assert the SSE stream terminated with ``interrupted``, not ``end`` or ``error``."""
    data = context.response_data
    assert data.get("interrupted"), "Expected interrupted SSE event"
    assert not data.get("has_end_event"), "Interrupted stream must not emit end"
    assert not data.get("has_error_event"), "Interrupted stream must not emit error"


@then("The streamed partial response is non-empty before the user stop indicator")
def streamed_partial_before_indicator(context: Context) -> None:
    """Assert model text arrived before the interruption suffix."""
    text = context.response_data.get("response") or ""
    assert (
        _USER_STOP_INDICATOR in text
    ), f"Expected stop indicator in stream text, got: {text!r}"
    prefix = text.split(_USER_STOP_INDICATOR, maxsplit=1)[0]
    assert prefix.strip(), f"Expected model tokens before stop indicator, got: {text!r}"
