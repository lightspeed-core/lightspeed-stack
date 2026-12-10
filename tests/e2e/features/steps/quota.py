"""Step definitions for the quota management e2e feature (LCORE-4610).

A scenario acts as a user the service has never seen: a fresh uuid that the
shared "I use ... to ask question" step hands to the noop authentication as
the ``user_id`` query parameter, so the balances the scenario reads are its
own whatever the quota database already holds. The cluster balance is
shared, so it is only ever compared with an earlier reading of the same
scenario.
"""

import json
import time
import uuid
from typing import Any

from behave import (
    given,
    step,
    then,
    when,
)  # pyright: ignore[reportAttributeAccessIssue]
from behave.runner import Context

from tests.e2e.utils.utils import http_response_json_or_responses_sse_terminal

QUOTA_EXCEEDED_RESPONSE = "The quota has been exceeded"
CLUSTER_LIMITER = "ClusterQuotaLimiter"
HTTP_TOO_MANY_REQUESTS = 429
POLL_INTERVAL_SECONDS = 1.0


@given("I am a user the service has not seen before")
def fresh_user(context: Context) -> None:
    """Act as a user with a fresh id from now on.

    The id is sent by "I use ... to ask question" as the ``user_id`` query
    parameter, which the noop authentication takes as the caller.
    """
    context.request_user_id = str(uuid.uuid4())


@when(
    "I resend the question once a second until it is served, "
    "at most {attempts:d} times"
)
def resend_until_served(context: Context, attempts: int) -> None:
    """Resend the last question while it gets a 429, a bounded number of times.

    A rejected request costs no tokens, so repeating it cannot delay the
    renewal it waits for. The last response, served or not, is kept.
    """
    assert hasattr(context, "last_request"), "Send a question before resending"
    endpoint, payload = context.last_request
    for attempt in range(1, attempts + 1):
        context.execute_steps(
            f'When I use "{endpoint}" to ask question\n"""\n{json.dumps(payload)}\n"""'
        )
        if context.response.status_code != HTTP_TOO_MANY_REQUESTS:
            return
        if attempt < attempts:
            time.sleep(POLL_INTERVAL_SECONDS)
    raise AssertionError(
        f"Still rejected after {attempts} attempts: {context.response.text}"
    )


def _quota_exceeded_detail(user_id: str) -> dict[str, str]:
    """Expect ``detail`` for a user-scoped quota exhaustion (matches OpenAPI)."""
    return {
        "response": QUOTA_EXCEEDED_RESPONSE,
        "cause": f"User {user_id} has no available tokens",
    }


def _result(context: Context) -> dict[str, Any]:
    """Return usage and quota fields from the last served (200) response.

    Supports ``query`` and blocking ``responses`` JSON bodies, streamed
    ``responses`` terminal SSE objects, and ``infer`` JSON (not used for quotas).
    """
    assert context.response is not None, "Request needs to be performed first"
    assert (
        context.response.status_code == 200
    ), f"Expected a served request, got {context.response.status_code}"
    assert hasattr(context, "last_request"), "No last request on context"

    endpoint, payload = context.last_request
    if endpoint == "responses" and payload.get("stream"):
        result = http_response_json_or_responses_sse_terminal(context.response)
        assert isinstance(result, dict)
        return result
    return context.response.json()


def _turn_tokens(result: dict[str, Any]) -> int:
    """Return the input plus output tokens a served request reports."""
    usage = result.get("usage", result)
    assert (
        "input_tokens" in usage
    ), f"The response does not report token usage: {result}"
    assert (
        "output_tokens" in usage
    ), f"The response does not report token usage: {result}"
    return int(usage["input_tokens"]) + int(usage["output_tokens"])


def _available_quota(context: Context, name: str) -> int:
    """Return the balance a served request reports for the named limiter."""
    result = _result(context)
    quotas = result.get("available_quotas")
    assert isinstance(quotas, dict), f"No available_quotas in the response: {result}"
    assert name in quotas, f"No {name!r} in available_quotas {quotas}"
    return int(quotas[name])


def _assert_available_quota(
    context: Context, name: str, initial: int, *, at_least: bool
) -> None:
    """Check reported balance against initial quota minus the turn's token usage."""
    assert hasattr(
        context, "quota_turn_tokens"
    ), 'Run "The response reports a positive token usage of the turn" first'
    expected = initial - context.quota_turn_tokens
    actual = _available_quota(context, name)
    if at_least:
        assert actual >= expected, f"{name}: expected at least {expected}, got {actual}"
    else:
        assert actual == expected, f"{name}: expected {expected}, got {actual}"


@then("The response reports a positive token usage of the turn")
def positive_turn_usage(context: Context) -> None:
    """Keep the tokens of the turn; a provider counting none makes this step fail."""
    tokens = _turn_tokens(_result(context))
    assert tokens > 0, "The turn used no tokens, so it could not exhaust anything"
    context.quota_turn_tokens = tokens


@then('The available quota "{name}" is {initial:d} minus the tokens of the turn')
def available_quota_is(context: Context, name: str, initial: int) -> None:
    """Check that the reported balance is the initial quota less what the turn used."""
    _assert_available_quota(context, name, initial, at_least=False)


@then(
    'The available quota "{name}" is at least {initial:d} minus the tokens of the turn'
)
def available_quota_is_at_least(context: Context, name: str, initial: int) -> None:
    """Check balance is at least initial minus turn (renewal may have ticked more than once)."""
    _assert_available_quota(context, name, initial, at_least=True)


@then('The available quota "{name}" is reported')
def available_quota_is_reported(context: Context, name: str) -> None:
    """Check that the named limiter is among the reported balances."""
    _available_quota(context, name)


@step("I remember the available cluster quota")
def remember_cluster_quota(context: Context) -> None:
    """Keep the cluster balance the last served response reported."""
    context.quota_remembered_cluster = _available_quota(context, CLUSTER_LIMITER)


def _cluster_quota_went_down_by_the_turn(context: Context) -> None:
    """Check that only the turn was charged to the cluster since the balance was remembered."""
    assert hasattr(
        context, "quota_remembered_cluster"
    ), 'Run "I remember the available cluster quota" first'
    assert hasattr(
        context, "quota_turn_tokens"
    ), 'Run "The response reports a positive token usage of the turn" first'
    expected = context.quota_remembered_cluster - context.quota_turn_tokens
    actual = _available_quota(context, CLUSTER_LIMITER)
    assert actual == expected, (
        f"Cluster balance {context.quota_remembered_cluster} should have gone down "
        f"by {context.quota_turn_tokens} to {expected}, got {actual}"
    )


@then(
    "The available cluster quota went down by the tokens of the turn "
    "since I remembered it"
)
def cluster_quota_went_down_by_the_turn(context: Context) -> None:
    """Only the turn was charged to the cluster since the balance was remembered."""
    _cluster_quota_went_down_by_the_turn(context)


@then(
    "The rejected request cost nothing: the available cluster quota went down "
    "only by the tokens of this turn since I remembered it"
)
def rejected_request_cost_nothing(context: Context) -> None:
    """Check that a rejected request in between left the cluster balance alone.

    The balance can only be read through a served request, so the proof is
    that the served turn after the rejection is the only thing charged since
    the balance was remembered before the rejection.
    """
    _cluster_quota_went_down_by_the_turn(context)


@then("The response is the quota exceeded error for that user")
def quota_exceeded_error(context: Context) -> None:
    """Check that the body is the quota error naming the scenario's user."""
    assert context.response is not None, "Request needs to be performed first"
    assert hasattr(
        context, "request_user_id"
    ), 'Run "I am a user the service has not seen before" first'
    body = context.response.json()
    assert "detail" in body, f"No detail in the error body: {body}"
    assert body["detail"] == _quota_exceeded_detail(
        context.request_user_id
    ), f"Unexpected error body: {body}"
