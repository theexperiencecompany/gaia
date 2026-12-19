"""Analytics capture: prepare_capture (libs/shared/py/analytics/client.py:81) and is_active_use (activity.py:19).

Rules: a fact sent again is the same PostHog row, so its uuid, event, timestamp and distinct id
are the same on every send and the timestamp is the fact's own time, never the clock; an event
without a Dedupe carries neither; two facts with different keys are two rows; an at-most-once
event refuses a send with no dedupe key; only a user's own chat message or workflow run counts
as using GAIA.
Why: PostHog merges duplicates only when those four fields match, so a retried webhook or a
replayed job double-counts revenue and active users if any of them moves between sends, and an
agent's work counted as use makes every scheduled workflow an active user.
"""

from datetime import UTC, datetime

from shared.py.analytics.activity import is_active_use
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.catalog.auth import UserActive, UserSessionResumed
from shared.py.analytics.catalog.base import Surface
from shared.py.analytics.catalog.chat import ChatMessageSubmitted
from shared.py.analytics.client import IGNORE_SENT_AT, Dedupe, prepare_capture
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.analytics.identity import UserId

USER = UserId("6812f0b3c9a14e2b7d5a91cc")
KEYS = ("2026-12-19", "2026-12-20", "pay_1", "x:y")
RESUMED = UserSessionResumed(method="wos_session_cookie", has_completed_onboarding=True)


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


def dedupe_identity_comes_from_the_fact(
    key_index: int, first_second: int, second_second: int
) -> None:
    """Check a resend at another time is the same uuid, and an event without a Dedupe carries no identity."""
    assert 0 <= key_index < len(KEYS)
    assert 1_500_000_000 <= first_second <= 2_000_000_000
    assert 1_500_000_000 <= second_second <= 2_000_000_000
    key = KEYS[key_index]
    first = prepare_capture(USER, RESUMED, Surface.WEB, Dedupe(key, _occurred_at(first_second)))
    resend = prepare_capture(USER, RESUMED, Surface.WEB, Dedupe(key, _occurred_at(second_second)))
    assert first.uuid is not None
    assert first.uuid == resend.uuid
    assert first.timestamp == _occurred_at(first_second)
    assert first.properties[IGNORE_SENT_AT] is True
    assert prepare_capture(USER, RESUMED, Surface.WEB).uuid is None
    assert prepare_capture(USER, RESUMED, Surface.WEB).timestamp is None


def a_different_key_is_a_different_row(first: int, second: int, seconds: int) -> None:
    """Check two facts of one user and event that differ in their key reach PostHog as two rows."""
    assert 0 <= first < len(KEYS) and 0 <= second < len(KEYS) and first != second
    assert 0 <= seconds < 4_000_000_000
    first_key, second_key = KEYS[first], KEYS[second]
    with analytics_context(worker_context(Trigger.SYSTEM)):
        first_row = prepare_capture(
            USER, UserActive(), Surface.SERVER, Dedupe(first_key, _occurred_at(seconds))
        )
        second_row = prepare_capture(
            USER, UserActive(), Surface.SERVER, Dedupe(second_key, _occurred_at(seconds))
        )
    assert first_row.uuid != second_row.uuid


def an_at_most_once_event_needs_its_key() -> None:
    """Check a capture of an at-most-once event with no dedupe is refused, never sent unkeyed."""
    assert UserActive.at_most_once_ttl is not None
    with analytics_context(worker_context(Trigger.SYSTEM)):
        try:
            prepare_capture(USER, UserActive(), Surface.SERVER, None)
        except ValueError:
            return
    raise AssertionError("an at-most-once event was prepared without a dedupe key")


def only_a_users_own_message_counts_as_use(actor_index: int) -> None:
    """Check agent and staff work never marks the day active, and a user's chat message does."""
    assert 0 <= actor_index <= 2
    actor = list(Actor)[actor_index]
    attribution = Attribution(actor=actor, trigger=list(Trigger)[0], surface=list(EntrySurface)[0])
    assert not is_active_use(RESUMED, attribution)
    message_counts = is_active_use(ChatMessageSubmitted.model_construct(), attribution)
    assert message_counts == (actor is Actor.USER)
