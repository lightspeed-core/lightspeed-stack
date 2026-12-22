"""Behave steps for POST /v1/streaming_query/interrupt."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import requests
from behave import (
    then,
    when,
)  # pyright: ignore[reportAttributeAccessIssue]
from behave.runner import Context

from tests.e2e.features.steps.llm_query_response import (
    DEFAULT_LLM_TIMEOUT,
    _parse_streaming_response,
)
from tests.e2e.utils.utils import replace_placeholders, request_with_transient_retry

# Keep in sync with production strings (e2e steps avoid src imports).
_USER_STOP_INDICATOR = "Response stopped by the user."
_CROSS_USER_INTERRUPT_CALLER_ID = "00000001-0001-0001-0001-000000000999"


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
    authorized: bool,
    interrupt_user_id: str | None = None,
) -> None:
    if not authorized:
        interrupt_params = None
    elif interrupt_user_id is not None:
        interrupt_params = {"user_id": interrupt_user_id}
    else:
        interrupt_params = None

    context.response = request_with_transient_retry(
        method="POST",
        url=_url(context, "streaming_query", "interrupt"),
        json={"request_id": request_id},
        headers=context.auth_headers if authorized else {},
        params=interrupt_params,
        timeout=30,
    )
    context.use_streaming_response_data = False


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
    _post_interrupt(context, session.request_id, authorized=True)


@when("I interrupt the active streaming query with authorization as a different user")
def interrupt_active_stream_as_different_user(context: Context) -> None:
    """POST interrupt as a noop-auth user that does not own the in-flight stream."""
    session = _active_stream(context)
    assert session.request_id is not None
    _post_interrupt(
        context,
        session.request_id,
        authorized=True,
        interrupt_user_id=_CROSS_USER_INTERRUPT_CALLER_ID,
    )


@when(
    'I interrupt streaming query with request_id "{request_id}" without authorization'
)
def interrupt_without_authorization(context: Context, request_id: str) -> None:
    """POST interrupt with no Authorization header."""
    _post_interrupt(context, request_id, authorized=False)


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
