"""Step definitions for the quota management e2e feature (LCORE-4610).

A scenario acts as a user the service has never seen: a fresh uuid that the
shared "I use ... to ask question" step hands to the noop authentication as
the ``user_id`` query parameter, so the balances the scenario reads are its
own whatever the quota database already holds. The cluster balance is
shared, so it is only ever compared with an earlier reading of the same
scenario.
"""

import time
import uuid
from typing import Any

from behave import given, step, then  # pyright: ignore[reportAttributeAccessIssue]
from behave.runner import Context

from tests.e2e.utils.utils import http_response_json_or_responses_sse_terminal

QUOTA_EXCEEDED_RESPONSE = "The quota has been exceeded"
CLUSTER_LIMITER = "ClusterQuotaLimiter"

# Must match lightspeed-stack-quota-renewal.yaml limiter period and scheduler.period.
_RENEWAL_LIMITER_PERIOD_SECONDS = 3
_RENEWAL_SCHEDULER_PERIOD_SECONDS = 1
# One limiter period plus one scheduler tick so exactly one increase is eligible.
_RENEWAL_E2E_WAIT_SECONDS = (
    _RENEWAL_LIMITER_PERIOD_SECONDS + _RENEWAL_SCHEDULER_PERIOD_SECONDS
)


@given("I am a user the service has not seen before")
def fresh_user(context: Context) -> None:
    """Act as a user with a fresh id from now on.

    The id is sent by "I use ... to ask question" as the ``user_id`` query
    parameter, which the noop authentication takes as the caller.
    """
    context.request_user_id = str(uuid.uuid4())


@step("I wait for {seconds:d} seconds")
def wait_for_seconds(context: Context, seconds: int) -> None:
    """Block for the given wall-clock duration."""
    assert seconds >= 0, f"Wait duration must be non-negative, got {seconds}"
    time.sleep(seconds)


@step("I wait for one quota scheduler renewal")
def wait_for_one_quota_scheduler_renewal(context: Context) -> None:
    """Sleep long enough for a single quota_increase, not a second one.

    Tied to ``lightspeed-stack-quota-renewal.yaml`` (3s user limiter period, 1s
    scheduler tick, 4s sleep). The renewal scenario expects exactly one
    +1_000_000 before the next request.
    """
    time.sleep(_RENEWAL_E2E_WAIT_SECONDS)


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


def _assert_available_quota(context: Context, name: str, initial: int) -> None:
    """Check reported balance against initial quota minus the turn's token usage."""
    assert hasattr(
        context, "quota_turn_tokens"
    ), 'Run "The response reports a positive token usage of the turn" first'
    expected = initial - context.quota_turn_tokens
    actual = _available_quota(context, name)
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
    _assert_available_quota(context, name, initial)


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
    "The available cluster quota went down by the tokens of the last turn "
    "since I remembered it"
)
def cluster_quota_went_down_by_the_turn(context: Context) -> None:
    """Only the turn was charged to the cluster since the balance was remembered."""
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
