"""Unit tests for the non-persisting in-memory conversation cache.

The in-memory cache is a non-persisting implementation (its ``get`` returns an
empty list and ``insert_or_append`` is a no-op). The summary operations follow
the same contract: ``store_summary`` validates the key but does not persist, and
``get_summaries`` always returns an empty list.
"""

import pytest

from cache.cache_entry import CacheEntry
from cache.in_memory_cache import InMemoryCache
from models.compaction import ConversationSummary
from models.config import InMemoryCacheConfig
from utils import suid

USER_ID = suid.get_suid()
CONVERSATION_ID = suid.get_suid()

summary_1 = ConversationSummary(
    summary_text="Summary chunk for the in-memory cache test.",
    summarized_through_turn=8,
    token_count=9,
    created_at="2025-10-03T09:31:29Z",
    model_used="openai/gpt-5.6-luna",
)


@pytest.fixture(name="cache_fixture")
def cache() -> InMemoryCache:
    """Construct an initialized in-memory cache for tests."""
    c = InMemoryCache(InMemoryCacheConfig(max_entries=100))
    c.initialize_cache()
    return c


@pytest.fixture(name="entry")
def entry_fixture() -> CacheEntry:
    """Build a valid conversation turn for write operations."""
    return CacheEntry(
        query="How do I view a project?",
        response="Open the project details page.",
        provider="example",
        model="chat",
        started_at="2025-10-03T09:31:25Z",
        completed_at="2025-10-03T09:31:29Z",
    )


def test_connect_reports_connected_and_ready(cache_fixture: InMemoryCache) -> None:
    """Connect the in-memory cache and verify its lifecycle status."""
    cache_fixture.connect()

    assert cache_fixture.connected() is True
    assert cache_fixture.ready() is True


@pytest.mark.parametrize(
    ("user_id", "skip_user_id_check"), [(USER_ID, False), ("external-user", True)]
)
def test_writes_leave_conversation_reads_empty(
    cache_fixture: InMemoryCache,
    entry: CacheEntry,
    user_id: str,
    skip_user_id_check: bool,
) -> None:
    """Accept a turn and topic summary and keep conversation reads empty."""
    cache_fixture.insert_or_append(user_id, CONVERSATION_ID, entry, skip_user_id_check)
    cache_fixture.set_topic_summary(
        user_id, CONVERSATION_ID, "Viewing a project", skip_user_id_check
    )

    assert cache_fixture.get(user_id, CONVERSATION_ID, skip_user_id_check) == []
    assert cache_fixture.list(user_id, skip_user_id_check) == []


def test_delete_missing_conversation_succeeds(cache_fixture: InMemoryCache) -> None:
    """Report success when deleting a valid conversation from an empty cache."""
    assert cache_fixture.delete(USER_ID, CONVERSATION_ID) is True


def test_get_rejects_invalid_user_id(cache_fixture: InMemoryCache) -> None:
    """Validate user IDs by default when retrieving conversation history."""
    with pytest.raises(ValueError, match="Invalid user ID"):
        cache_fixture.get("external-user", CONVERSATION_ID)


def test_insert_validates_conversation_id_when_user_check_is_skipped(
    cache_fixture: InMemoryCache, entry: CacheEntry
) -> None:
    """Validate the conversation ID even when an external user ID is accepted."""
    with pytest.raises(ValueError, match="Invalid conversation ID"):
        cache_fixture.insert_or_append(
            "external-user", "invalid-conversation", entry, skip_user_id_check=True
        )


def test_list_rejects_invalid_user_id(cache_fixture: InMemoryCache) -> None:
    """Validate the user ID before listing conversations."""
    with pytest.raises(ValueError, match="Invalid user ID"):
        cache_fixture.list("external-user")


def test_store_summary_is_noop(cache_fixture: InMemoryCache) -> None:
    """store_summary accepts a summary without persisting (in-memory cache)."""
    cache_fixture.store_summary(USER_ID, CONVERSATION_ID, summary_1)


def test_get_summaries_returns_empty(cache_fixture: InMemoryCache) -> None:
    """get_summaries always returns an empty list for the in-memory cache."""
    cache_fixture.store_summary(USER_ID, CONVERSATION_ID, summary_1)
    assert cache_fixture.get_summaries(USER_ID, CONVERSATION_ID) == []


def test_store_summary_validates_conversation_id(cache_fixture: InMemoryCache) -> None:
    """store_summary validates the conversation ID like the other operations."""
    with pytest.raises(ValueError, match="Invalid conversation ID"):
        cache_fixture.store_summary(USER_ID, "not-a-valid-uuid", summary_1)


def test_get_summaries_validates_conversation_id(cache_fixture: InMemoryCache) -> None:
    """get_summaries validates the conversation ID like the other operations."""
    with pytest.raises(ValueError, match="Invalid conversation ID"):
        cache_fixture.get_summaries(USER_ID, "not-a-valid-uuid")


def test_replace_summaries_is_noop(cache_fixture: InMemoryCache) -> None:
    """replace_summaries accepts a fold without persisting (in-memory cache)."""
    cache_fixture.replace_summaries(USER_ID, CONVERSATION_ID, summary_1)
    assert cache_fixture.get_summaries(USER_ID, CONVERSATION_ID) == []


def test_replace_summaries_validates_conversation_id(
    cache_fixture: InMemoryCache,
) -> None:
    """replace_summaries validates the conversation ID like the other operations."""
    with pytest.raises(ValueError, match="Invalid conversation ID"):
        cache_fixture.replace_summaries(USER_ID, "not-a-valid-uuid", summary_1)
