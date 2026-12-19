"""Analytics capture identity: shared/py/analytics/client.py prepare_capture (:77).

Rules: a fact sent again is the same PostHog row, so its uuid, event, timestamp and distinct id
are the same on every send and the timestamp is the fact's own time, never the clock; two facts
with different keys are two rows; an at-most-once event refuses a send with no dedupe key.
Why: PostHog merges duplicates only when those four fields match, so a retried webhook or a
replayed job double-counts revenue and active users if any of them moves between sends.
"""

from datetime import UTC, datetime

from shared.py.analytics import Dedupe, UserId, prepare_capture
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.catalog.auth import UserActive
from shared.py.analytics.catalog.base import Surface
from shared.py.analytics.context import analytics_context, worker_context

USER = UserId("6812f0b3c9a14e2b7d5a91cc")
KEYS = ("2026-12-19", "2026-12-20", "pay_1", "pay_2")


def _occurred_at(seconds: int) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


def a_resent_fact_is_the_same_row(which: int, seconds: int) -> None:
    """Check two sends of one fact agree on uuid, event, timestamp and distinct id, and the timestamp is the fact's."""
    assert 0 <= which < len(KEYS)
    assert 0 <= seconds < 4_000_000_000
    key = KEYS[which]
    with analytics_context(worker_context(Trigger.SYSTEM)):
        first = prepare_capture(
            USER, UserActive(), Surface.SERVER, Dedupe(key, _occurred_at(seconds))
        )
        second = prepare_capture(
            USER, UserActive(), Surface.SERVER, Dedupe(key, _occurred_at(seconds))
        )
    assert first.uuid is not None
    assert first.timestamp == _occurred_at(seconds)
    assert (first.uuid, first.event, first.timestamp, first.distinct_id) == (
        second.uuid,
        second.event,
        second.timestamp,
        second.distinct_id,
    )


def a_different_key_is_a_different_row(first: int, second: int, seconds: int) -> None:
    """Check two facts of one user and event that differ in their key reach PostHog as two rows."""
    assert 0 <= first < len(KEYS) and 0 <= second < len(KEYS) and first != second
    assert 0 <= seconds < 4_000_000_000
    first_key, second_key = KEYS[first], KEYS[second]
    with analytics_context(worker_context(Trigger.SYSTEM)):
        first = prepare_capture(
            USER, UserActive(), Surface.SERVER, Dedupe(first_key, _occurred_at(seconds))
        )
        second = prepare_capture(
            USER, UserActive(), Surface.SERVER, Dedupe(second_key, _occurred_at(seconds))
        )
    assert first.uuid != second.uuid


def an_at_most_once_event_needs_its_key() -> None:
    """Check a capture of an at-most-once event with no dedupe is refused, never sent unkeyed."""
    assert UserActive.at_most_once_ttl is not None
    with analytics_context(worker_context(Trigger.SYSTEM)):
        try:
            prepare_capture(USER, UserActive(), Surface.SERVER, None)
        except ValueError:
            return
    raise AssertionError("an at-most-once event was prepared without a dedupe key")
