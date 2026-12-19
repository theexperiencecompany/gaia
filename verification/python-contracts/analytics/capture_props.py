"""Analytics capture: prepare_capture (libs/shared/py/analytics/client.py:81) and is_active_use (activity.py:19).

Rules: a captured event with a Dedupe takes its uuid from (event, person, key) and its timestamp
from the fact, never from the clock, so every resend is one PostHog row; an event without a
Dedupe carries neither; only a user's own chat message or workflow run counts as using GAIA.
Why: PostHog merges duplicates only when uuid, event, timestamp and distinct_id all match, and an
agent's work counted as use makes every scheduled workflow an active user.
"""

from datetime import UTC, datetime

from shared.py.analytics.activity import is_active_use
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.catalog.auth import UserSessionResumed
from shared.py.analytics.catalog.base import Surface
from shared.py.analytics.catalog.chat import ChatMessageSubmitted
from shared.py.analytics.client import IGNORE_SENT_AT, Dedupe, prepare_capture
from shared.py.analytics.identity import UserId

KEYS = ("a", "b", "2026-12-19", "x:y")
USER = UserId("507f1f77bcf86cd799439011")
RESUMED = UserSessionResumed(method="wos_session_cookie", has_completed_onboarding=True)


def dedupe_identity_comes_from_the_fact(
    key_index: int, first_second: int, second_second: int
) -> None:
    """Check a resend at another time is the same uuid, and the row's time is the fact's."""
    assert 0 <= key_index < len(KEYS)
    assert 1_500_000_000 <= first_second <= 2_000_000_000
    assert 1_500_000_000 <= second_second <= 2_000_000_000
    key = KEYS[key_index]
    first = prepare_capture(
        USER, RESUMED, Surface.WEB, Dedupe(key, datetime.fromtimestamp(first_second, UTC))
    )
    resend = prepare_capture(
        USER, RESUMED, Surface.WEB, Dedupe(key, datetime.fromtimestamp(second_second, UTC))
    )
    assert first.uuid is not None
    assert first.uuid == resend.uuid
    assert first.timestamp == datetime.fromtimestamp(first_second, UTC)
    assert first.properties[IGNORE_SENT_AT] is True
    assert prepare_capture(USER, RESUMED, Surface.WEB).uuid is None
    assert prepare_capture(USER, RESUMED, Surface.WEB).timestamp is None


def two_facts_are_two_rows(first_index: int, second_index: int) -> None:
    """Check different keys give different uuids, so distinct facts never merge."""
    assert 0 <= first_index < len(KEYS)
    assert 0 <= second_index < len(KEYS)
    assert first_index != second_index
    first_key, second_key = KEYS[first_index], KEYS[second_index]
    at = datetime(2026, 12, 19, tzinfo=UTC)
    first = prepare_capture(USER, RESUMED, Surface.WEB, Dedupe(first_key, at))
    second = prepare_capture(USER, RESUMED, Surface.WEB, Dedupe(second_key, at))
    assert first.uuid != second.uuid


def only_a_users_own_message_counts_as_use(actor_index: int) -> None:
    """Check agent and staff work never marks the day active, and a user's chat message does."""
    assert 0 <= actor_index <= 2
    actor = list(Actor)[actor_index]
    attribution = Attribution(actor=actor, trigger=list(Trigger)[0], surface=list(EntrySurface)[0])
    assert not is_active_use(RESUMED, attribution)
    message_counts = is_active_use(ChatMessageSubmitted.model_construct(), attribution)
    assert message_counts == (actor is Actor.USER)
