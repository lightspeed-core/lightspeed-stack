"""Step definitions for OKP MCP RAG retrieval tests."""

import os
from typing import Any
from urllib.parse import urlparse

import requests
from behave import given, then  # pyright: ignore[reportAttributeAccessIssue]
from behave.runner import Context

from tests.e2e.utils.utils import is_konflux_environment

# Offline OKP citations join source_path with rhokp_url. Local runs use the YAML
# default (localhost:8081); Konflux library mode sets RH_SERVER_OKP on the LCS pod.
_LOCAL_OFFLINE_DOC_URL_MARKERS: tuple[str, ...] = ("localhost:8081",)
_KONFLUX_OFFLINE_DOC_URL_MARKERS: tuple[str, ...] = ("okp-service-svc",)

# ── Response Body Extraction ──


def _get_response_body(context: Context) -> dict[str, Any]:
    """Return the response body dict, handling both JSON and streaming formats."""
    if getattr(context, "use_streaming_response_data", False):
        return context.response_data
    return context.response.json()


# ── Data Extractors ──


def _get_file_search_results(context: Context) -> list[dict[str, Any]]:
    """Extract file_search results from Responses API ``output`` items.

    Query API bodies have no ``output`` array, so this returns an empty list
    there. Use ``_get_rag_chunks`` when either endpoint is possible.
    """
    body = _get_response_body(context)
    results: list[dict[str, Any]] = []
    for item in body.get("output") or []:
        if item.get("type") == "file_search_call":
            results.extend(item.get("results") or [])
    return results


def _get_rag_chunks(context: Context) -> list[dict[str, Any]]:
    """Extract RAG chunks from a query or Responses API body.

    Query and streaming_query put chunks on ``rag_chunks``. The Responses API
    has no such field; tool RAG chunks are ``file_search_call.results`` in
    ``output``, so this falls through to ``_get_file_search_results``.
    """
    body = _get_response_body(context)
    if body.get("rag_chunks") is not None:
        return body["rag_chunks"]
    return _get_file_search_results(context)


def _get_referenced_documents(context: Context) -> list[dict[str, Any]]:
    """Extract referenced_documents from response body."""
    body = _get_response_body(context)
    return body.get("referenced_documents") or []


def _get_tool_calls(context: Context) -> list[dict[str, Any]]:
    """Extract tool_calls from a query API response body."""
    body = _get_response_body(context)
    if body.get("tool_calls") is not None:
        return body["tool_calls"]
    return []


# ── Generic Field Accessors ──


def _get_nested_field(item: dict[str, Any], field_path: str) -> Any:
    """Get a field from item, supporting nested access via dot notation.

    Examples:
        _get_nested_field(chunk, "score") -> chunk.get("score")
        _get_nested_field(chunk, "attributes.reference_url")
            -> chunk.get("attributes", {}).get("reference_url")

    Parameters:
        item: Dictionary to extract field from.
        field_path: Field path, using dots for nested access.

    Returns:
        Field value or None if not found.

    """
    keys = field_path.split(".")
    value: Any = item
    for key in keys:
        if isinstance(value, dict):
            value = value.get(key)
        else:
            return None
    return value


# ── Generic Assertion Helpers ──


def _assert_count_matches(items: list, expected_count: int, item_type: str) -> None:
    """Assert the number of items matches the expected count.

    Parameters:
        items: List of items to check.
        expected_count: Expected number of items.
        item_type: Human-readable item type for error messages.

    Raises:
        AssertionError: If count doesn't match.

    """
    actual_count = len(items)
    assert (
        actual_count == expected_count
    ), f"Expected {expected_count} {item_type}, but found {actual_count}"


def _assert_not_empty(items: list, item_type: str) -> None:
    """Assert the collection is not empty.

    Parameters:
        items: List of items to check.
        item_type: Human-readable item type for error messages.

    Raises:
        AssertionError: If collection is empty.

    """
    assert len(items) > 0, f"{item_type} is empty — no items were found"


def _assert_empty(items: list, item_type: str) -> None:
    """Assert the collection is empty.

    Parameters:
        items: List of items to check.
        item_type: Human-readable item type for error messages.

    Raises:
        AssertionError: If collection is not empty.

    """
    assert len(items) == 0, f"Expected no {item_type}, but found {len(items)}"


def _assert_field_not_empty(
    items: list[dict[str, Any]], field_path: str, item_type: str
) -> None:
    """Assert every item has a non-empty value for the specified field.

    Parameters:
        items: List of items to check.
        field_path: Field path to check (supports dot notation).
        item_type: Human-readable item type for error messages.

    Raises:
        AssertionError: If any item has empty or missing field.

    """
    assert items, f"No {item_type} to check"
    for i, item in enumerate(items):
        value = _get_nested_field(item, field_path)
        assert value is not None, f"{field_path} should be set"
        assert value != "", (
            f"Expected non-empty {field_path} in {item_type}[{i}], "
            f"but found {value!r}"
        )


def _offline_okp_doc_url_markers() -> tuple[str, ...]:
    """Return acceptable doc_url authorities (host or host:port) for offline OKP."""
    if is_konflux_environment():
        return _KONFLUX_OFFLINE_DOC_URL_MARKERS
    override = os.getenv("RH_SERVER_OKP", "").strip()
    if override:
        host = urlparse(override).netloc
        if host:
            return (host, *_LOCAL_OFFLINE_DOC_URL_MARKERS)
    return _LOCAL_OFFLINE_DOC_URL_MARKERS


def _assert_offline_okp_doc_urls(items: list[dict[str, Any]], item_type: str) -> None:
    """Assert each item's doc_url matches the offline OKP base for this environment."""
    authorities = _offline_okp_doc_url_markers()
    assert items, f"No {item_type} to check"
    for i, item in enumerate(items):
        doc_url = str(_get_nested_field(item, "doc_url") or "")
        netloc = urlparse(doc_url).netloc
        assert any(
            netloc
            and (netloc == auth if ":" in auth else netloc.partition(":")[0] == auth)
            for auth in authorities
        ), (
            f"Expected offline OKP doc_url in {item_type}[{i}] to use authority in "
            f"{authorities!r}, but found {doc_url!r} (netloc {netloc!r})"
        )


def _assert_field_contains(
    items: list[dict[str, Any]], field_path: str, substring: str, item_type: str
) -> None:
    """Assert every item's field contains the expected substring (case-insensitive).

    Parameters:
        items: List of items to check.
        field_path: Field path to check (supports dot notation).
        substring: Expected substring.
        item_type: Human-readable item type for error messages.

    Raises:
        AssertionError: If any item's field doesn't contain substring.

    """
    assert items, f"No {item_type} to check"
    for i, item in enumerate(items):
        value = _get_nested_field(item, field_path)
        assert substring.lower() in str(value).lower(), (
            f"Expected {substring!r} in {item_type}[{i}].{field_path}, "
            f"but found {value!r}"
        )


def _assert_field_matches(
    items: list[dict[str, Any]], field_path: str, expected: Any, item_type: str
) -> None:
    """Assert every item's field matches the expected value.

    For fields that might be nested (e.g., source in attributes), checks both
    the direct field and the attributes.field path.

    Parameters:
        items: List of items to check.
        field_path: Field path to check (supports dot notation).
        expected: Expected value.
        item_type: Human-readable item type for error messages.

    Raises:
        AssertionError: If any item's field doesn't match expected value.

    """
    assert items, f"No {item_type} to check"
    for i, item in enumerate(items):
        actual = _get_nested_field(item, field_path)
        # Fallback: check if field exists in attributes
        if actual is None and "." not in field_path:
            actual = _get_nested_field(item, f"attributes.{field_path}")
        assert actual == expected, (
            f"Expected {field_path}={expected!r} in {item_type}[{i}], "
            f"but found {actual!r}"
        )


def _assert_has_fields(
    items: list[dict[str, Any]], required_fields: set[str], item_type: str
) -> None:
    """Assert every item has all required fields.

    Parameters:
        items: List of items to check.
        required_fields: Set of required field names.
        item_type: Human-readable item type for error messages.

    Raises:
        AssertionError: If any item is missing required fields.

    """
    assert items, f"No {item_type} to check"
    for i, item in enumerate(items):
        missing = required_fields - set(item.keys())
        assert not missing, (
            f"Expected fields {required_fields} in {item_type}[{i}], "
            f"but missing {missing}. Available fields: {list(item.keys())}"
        )


# ── Given steps ──


@given("OKP is reachable via MCP from LCS")
def okp_is_reachable_via_mcp_from_lcs(context: Context) -> None:
    """Verify the in-cluster OKP ``/mcp`` endpoint is reachable from the LCS pod."""
    _ = context
    if not is_konflux_environment():
        raise RuntimeError(
            "OKP MCP reachability is only checked in Konflux "
            "(e2e-ops check-okp-mcp-from-lcs from the lightspeed-stack pod)."
        )

    from tests.e2e.utils.prow_utils import assert_okp_mcp_reachable_from_lcs

    assert_okp_mcp_reachable_from_lcs()


@given("The OKP service is unavailable")
def okp_service_is_unavailable(context: Context) -> None:
    """Stop the OKP workload pod to simulate MCP unavailability (Konflux only)."""
    context.okp_was_running = False

    if not is_konflux_environment():
        raise RuntimeError(
            "OKP disruption is only supported in Konflux "
            "(pod disruption via e2e-ops disrupt-okp)."
        )

    from tests.e2e.utils.prow_utils import disrupt_in_cluster_okp_pod

    was_running = disrupt_in_cluster_okp_pod()
    if was_running:
        context.okp_was_running = True
        print("✓ OKP service pod disrupted in Konflux environment")
    else:
        print("✓ OKP service pod was not running")


# ── Then Steps: rag_chunks Assertions ──


@then("The number of rag_chunk returned is {count:d}")
def check_rag_chunk_count(context: Context, count: int) -> None:
    """Assert the number of rag_chunks matches the expected count."""
    chunks = _get_rag_chunks(context)
    _assert_count_matches(chunks, count, "rag_chunks")


@then("Each rag_chunk has a non-empty score")
def check_rag_chunk_scores(context: Context) -> None:
    """Assert every rag_chunk has a non-empty score."""
    chunks = _get_rag_chunks(context)
    _assert_field_not_empty(chunks, "score", "rag_chunks")


@then('Each rag_chunk source is "{source}"')
def check_rag_chunk_source(context: Context, source: str) -> None:
    """Assert every rag_chunk has the expected source."""
    chunks = _get_rag_chunks(context)
    _assert_field_matches(chunks, "source", source, "rag_chunks")


@then('Each rag_chunk attributes.product is one of "{allowed_products}"')
def check_rag_chunk_product_allowlist(context: Context, allowed_products: str) -> None:
    """Assert ``attributes.product`` is in the comma-separated ``allowed_products`` list."""
    allowlist = {slug.strip() for slug in allowed_products.split(",") if slug.strip()}
    assert allowlist, "product allowlist must not be empty"
    chunks = _get_rag_chunks(context)
    assert chunks, "No rag_chunks to check"
    for i, chunk in enumerate(chunks):
        product = _get_nested_field(chunk, "attributes.product")
        slugs = product if isinstance(product, list) else [product]
        for slug in slugs:
            assert slug in allowlist, (
                f"Expected rag_chunks[{i}].attributes.product in {sorted(allowlist)!r}, "
                f"but found {slug!r}"
            )


@then('Each rag_chunk reference_url contains "{domain}"')
def check_rag_chunk_reference_url(context: Context, domain: str) -> None:
    """Assert every rag_chunk's reference_url contains the expected domain."""
    chunks = _get_rag_chunks(context)
    # Check both possible field paths for reference_url
    assert chunks, "No rag_chunks to check"
    for i, chunk in enumerate(chunks):
        attrs = chunk.get("attributes") or {}
        ref_url = attrs.get("reference_url") or attrs.get("doc_url") or ""
        assert domain in str(ref_url), (
            f"Expected {domain!r} in rag_chunks[{i}].attributes.reference_url, "
            f"but found {ref_url!r}"
        )


# ── Then Steps: referenced_documents Assertions ──


@then("Each referenced_document has fields doc_url, doc_title, source, and document_id")
def check_referenced_document_fields(context: Context) -> None:
    """Assert every referenced_document has the required fields."""
    docs = _get_referenced_documents(context)
    required_fields = {"doc_url", "doc_title", "source", "document_id"}
    _assert_has_fields(docs, required_fields, "referenced_documents")


@then('Each referenced_document doc_url contains "{domain}"')
def check_referenced_document_doc_url(context: Context, domain: str) -> None:
    """Assert every referenced_document doc_url contains the expected domain."""
    docs = _get_referenced_documents(context)
    _assert_field_contains(docs, "doc_url", domain, "referenced_documents")


@then("Each referenced_document online doc_url is reachable")
def check_referenced_document_online_doc_url_reachable(context: Context) -> None:
    """GET each unique docs.redhat.com doc_url (curl UA); expect HTTP < 400."""
    headers = {"User-Agent": "curl/8.7.1"}  # default python-requests UA gets 403
    seen: set[str] = set()
    for doc in _get_referenced_documents(context):
        url = str(doc.get("doc_url") or "").strip()
        assert url, f"referenced_document doc_url is empty: {doc!r}"
        assert "docs.redhat.com" in url, f"unexpected doc_url {url!r}"
        probe = url.split("#", 1)[0]
        if probe in seen:
            continue
        seen.add(probe)
        with requests.get(
            probe, allow_redirects=True, timeout=15, headers=headers, stream=True
        ) as resp:
            assert resp.status_code < 400, f"{url!r} returned HTTP {resp.status_code}"


@then("Each referenced_document offline doc_url uses the OKP base host")
def check_referenced_document_offline_okp_doc_url(context: Context) -> None:
    """Assert offline OKP doc_urls use the local or in-cluster OKP base host."""
    docs = _get_referenced_documents(context)
    _assert_offline_okp_doc_urls(docs, "referenced_documents")


@then("Each referenced_document doc_title is not empty")
def check_referenced_document_doc_title(context: Context) -> None:
    """Assert every referenced_document has a non-empty doc_title."""
    docs = _get_referenced_documents(context)
    _assert_field_not_empty(docs, "doc_title", "referenced_documents")


@then('Each referenced_document doc_title contains "{substring}"')
def check_referenced_document_doc_title_contains(
    context: Context, substring: str
) -> None:
    """Assert every referenced_document doc_title contains the expected substring.

    Matching is case-insensitive.
    """
    docs = _get_referenced_documents(context)
    _assert_field_contains(docs, "doc_title", substring, "referenced_documents")


@then("The number of referenced_document returned is {count:d}")
def check_referenced_document_count(context: Context, count: int) -> None:
    """Assert the number of referenced_documents matches the expected count."""
    docs = _get_referenced_documents(context)
    _assert_count_matches(docs, count, "referenced_documents")


@then('Each referenced_document source is "{source}"')
def check_referenced_document_source(context: Context, source: str) -> None:
    """Assert every referenced_document has the expected source."""
    docs = _get_referenced_documents(context)
    _assert_field_matches(docs, "source", source, "referenced_documents")


@then("Each referenced_document has a non-empty document_id")
def check_referenced_document_id(context: Context) -> None:
    """Assert every referenced_document has a non-empty document_id."""
    docs = _get_referenced_documents(context)
    _assert_field_not_empty(docs, "document_id", "referenced_documents")


# ── Then Steps: tool_calls Assertions ──


@then('A tool_call has name "{name}"')
def check_tool_call_name(context: Context, name: str) -> None:
    """Assert at least one tool call has the expected name."""
    tool_calls = _get_tool_calls(context)
    assert tool_calls, "No tool_calls to check"
    names = [tc.get("name") for tc in tool_calls]
    assert (
        name in names
    ), f"Expected tool_call with name {name!r}, but found names {names!r}"


# ── Then Steps: Content and Results Assertions ──


@then("The response contains non-empty results")
def check_results_present(context: Context) -> None:
    """Assert the Responses API output contains non-empty file_search results."""
    results = _get_file_search_results(context)
    _assert_not_empty(results, "file_search results")


@then("The number of results returned is {count:d}")
def check_results_count(context: Context, count: int) -> None:
    """Assert the number of file_search results matches the expected count."""
    results = _get_file_search_results(context)
    _assert_count_matches(results, count, "file_search results")


# ── Then Steps: Empty Response Assertions ──


@then("The response contains no rag_chunks")
def check_no_rag_chunks(context: Context) -> None:
    """Assert the response has no rag_chunks (empty or absent)."""
    body = _get_response_body(context)
    chunks = body.get("rag_chunks") or []
    _assert_empty(chunks, "rag_chunks")


@then("The response contains no referenced_documents")
def check_no_referenced_documents(context: Context) -> None:
    """Assert the response has no referenced_documents (empty or absent)."""
    body = _get_response_body(context)
    docs = body.get("referenced_documents") or []
    _assert_empty(docs, "referenced_documents")
