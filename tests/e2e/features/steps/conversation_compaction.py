"""Step definitions for the conversation-compaction e2e feature (LCORE-2230).

Everything here observes compaction from outside the deployed stack — the
``context_status`` field on responses, the ``compaction`` event on the native
stream, and the conversation history the Conversations API serves. Steps
never import from or execute anything under ``src/``
(``docs/testing/e2e_testing.md``, "Choosing the Test Layer"); the internals
(buffer, additive summaries, blocking) are integration tests (LCORE-1574).
"""

import json
import os
from typing import Any, Optional

import yaml
from behave import given, then  # pyright: ignore
from behave.runner import Context

from tests.e2e.features.steps.common import get_active_lightspeed_stack_config_basename
from tests.e2e.utils.utils import absolute_repo_path, is_prow_environment

COMPACTION_MARKER_PREFIX = "[lightspeed:compaction-summary]"
"""Prefix of the message compaction stores each summary in."""


def _active_fixture_path(context: Context) -> str:
    """Resolve the fixture file the last ``The service uses ...`` step applied.

    Mirrors the lookup in ``common.configure_service``: the configuration
    directory from the Background, the deployment-mode subdirectory when it
    exists, and the active basename. The basename is read from the module
    state in ``common``, not from the context: behave drops attributes a step
    sets once the scenario ends, and ``configure_service`` returns early
    without setting them again when a scenario asks for the YAML that is
    already active. The repo-root ``lightspeed-stack.yaml`` copy is not used
    because on Prow the config is pushed into a ConfigMap and that file is
    never written.
    """
    config_name = get_active_lightspeed_stack_config_basename()
    assert config_name is not None, (
        "no lightspeed-stack configuration applied yet; "
        "run 'The service uses the ... configuration' first"
    )
    mode_dir = "library-mode"
    raw_base = getattr(context, "lightspeed_stack_config_directory", None)
    base = str(raw_base).strip().rstrip("/") if raw_base else "tests/e2e/configuration"
    mode_base = os.path.join(base, mode_dir)
    if is_prow_environment():
        mode_base = absolute_repo_path(mode_base)
        base = absolute_repo_path(base)
    if os.path.isdir(mode_base):
        return os.path.join(mode_base, config_name)
    return os.path.join(base, config_name)


def _sse_events(response_text: str) -> list[dict[str, Any]]:
    """Return the decoded SSE ``data:`` payloads of a streamed response, in order."""
    events: list[dict[str, Any]] = []
    for line in response_text.strip().split("\n"):
        if not line.startswith("data: "):
            continue
        try:
            events.append(json.loads(line[6:]))
        except json.JSONDecodeError:
            continue  # Skip malformed lines
    return events


def _first_index(events: list[dict[str, Any]], name: str) -> Optional[int]:
    """Return the position of the first event called ``name``, or None."""
    return next((i for i, e in enumerate(events) if e.get("event") == name), None)


@given("the active model has a registered context window")
def require_context_window_for_active_model(context: Context) -> None:
    """Fail the scenario when the active model has no ``context_windows`` entry.

    The scenarios rely on the deliberately small window the fixtures register
    under ``inference.context_windows`` for every provider/model pair the e2e
    workflows run against, so the third query crosses the threshold. Without
    an entry the model gets its listed or the 128K default window and the
    scenario could never reach ``summarized``; that is a configuration problem
    worth reporting, not a reason to pass quietly.

    The one environment where no entry can exist is the vLLM matrix, whose
    model id comes from an env var while mapping keys are not env-substituted.
    Those runs skip the whole feature on its ``@skip-on-vllm`` tag
    (``environment.before_scenario``) and never reach this step.

    Reads the fixture source file, never anything under ``src/``. The
    provider/model pair comes from the context, which already reflects the
    ``E2E_DEFAULT_*_OVERRIDE`` values on every path.
    """
    fixture_path = _active_fixture_path(context)
    with open(fixture_path, encoding="utf-8") as config_file:
        config = yaml.safe_load(config_file) or {}
    windows = (config.get("inference") or {}).get("context_windows") or {}
    model_key = f"{context.default_provider}/{context.default_model}"
    assert model_key in windows, (
        f"no context window registered for {model_key} in {fixture_path}; "
        f"compaction cannot trigger (registered: {sorted(windows)})"
    )


@then('The response context_status is "{status}"')
def check_context_status(context: Context, status: str) -> None:
    """Assert the non-streaming response reports the expected ``context_status`` (R7)."""
    assert context.response is not None, "Request needs to be performed first"
    response_json = context.response.json()
    assert (
        "context_status" in response_json
    ), f"context_status missing from response; keys: {list(response_json)}"
    actual = response_json["context_status"]
    assert actual == status, f"context_status is {actual!r}, expected {status!r}"


@then("The conversation history includes the following user queries")
def check_history_includes_user_queries(context: Context) -> None:
    """Assert every listed query is still a user message in the conversation (R6).

    Reads ``chat_history`` from the GET conversation response and collects the
    content of every ``user``-typed message across all turns; each row of the
    scenario's "User query" table must appear among them verbatim.
    """
    assert context.response is not None, "Request needs to be performed first"
    assert context.table is not None, "Table with column 'User query' is required"
    response_json = context.response.json()
    assert "chat_history" in response_json, "chat_history not found in response"
    user_queries = [
        message["content"].strip()
        for turn in response_json["chat_history"]
        for message in turn.get("messages", [])
        if message.get("type") == "user"
    ]
    for row in context.table:
        expected = row["User query"].strip()
        assert expected in user_queries, (
            f"user query {expected!r} not found in conversation history; "
            f"user queries present: {user_queries!r}"
        )


@then("The conversation history holds {turns:d} turns and no compaction summary marker")
def check_history_holds_no_marker(context: Context, turns: int) -> None:
    """Assert the history is the turns that were sent, with no summary marker (LCORE-3909).

    Compaction keeps each summary in the stored conversation as a synthetic
    user message that starts with a fixed prefix. The prefix is spelled out
    here, not imported, because steps never import from ``src/``.

    The number of turns is checked as well, so the step does not depend on the
    prefix alone: a marker is a user message, and every one of them returned
    would show up as a turn of its own.
    """
    assert context.response is not None, "Request needs to be performed first"
    response_json = context.response.json()
    assert "chat_history" in response_json, "chat_history not found in response"
    chat_history = response_json["chat_history"]
    markers = [
        message["content"]
        for turn in chat_history
        for message in turn.get("messages", [])
        if message.get("content", "").startswith(COMPACTION_MARKER_PREFIX)
    ]
    assert not markers, f"compaction summary markers in the history: {markers!r}"
    assert len(chat_history) == turns, (
        f"the history holds {len(chat_history)} turns, expected {turns}: "
        f"{[turn.get('messages', []) for turn in chat_history]!r}"
    )


@then("The streamed response contains a compaction event before the first token")
def check_compaction_event_precedes_tokens(context: Context) -> None:
    """Assert the stream announced compaction before any answer token (R12)."""
    assert context.response is not None, "Request needs to be performed first"
    events = _sse_events(context.response.text)
    names = [e.get("event") for e in events]
    compaction_at = _first_index(events, "compaction")
    assert compaction_at is not None, f"no compaction event in stream; events: {names}"
    token_at = _first_index(events, "token")
    assert token_at is None or compaction_at < token_at, (
        f"compaction event at position {compaction_at} came after the first "
        f"token at {token_at}; events: {names}"
    )


@then('The streamed response end event has context_status "{status}"')
def check_end_event_context_status(context: Context, status: str) -> None:
    """Assert the stream's ``end`` event payload carries the expected ``context_status`` (R7)."""
    assert context.response is not None, "Request needs to be performed first"
    events = _sse_events(context.response.text)
    end_at = _first_index(events, "end")
    assert (
        end_at is not None
    ), f"no end event in stream; events: {[e.get('event') for e in events]}"
    data = events[end_at].get("data") or {}
    assert "context_status" in data, f"end event carries no context_status: {data!r}"
    actual = data["context_status"]
    assert (
        actual == status
    ), f"end event context_status is {actual!r}, expected {status!r}"
