"""Which stored subscription is exactly the watch GAIA keeps on a thread todo's own thread."""

from datetime import UTC, datetime

import pytest

from app.constants.triggers import DEFAULT_COOLDOWN_SECONDS, GMAIL_NEW_MESSAGE_TRIGGER_NAME
from app.models.todo_models import ExternalRef, ExternalRefSource
from app.models.trigger_subscription_models import (
    ConditionMatch,
    ConditionOperator,
    SubscriptionAction,
    SubscriptionCondition,
    SubscriptionResolution,
    TriggerSubscription,
)
from app.services.todos.ref_watch_spec import RefWatch, ref_watch

pytestmark = pytest.mark.unit

THREAD = ExternalRef(
    source=ExternalRefSource.GMAIL_THREAD, id="18c2f0a9b7d4e611", account="acct_d5"
)
ON_THREAD = SubscriptionCondition(
    field_name="thread_id", operator=ConditionOperator.EQUALS, value=THREAD.id
)


def _watch() -> RefWatch:
    watch = ref_watch(THREAD)
    assert watch is not None
    return watch


def _own_watch() -> TriggerSubscription:
    return TriggerSubscription(
        trigger_name=GMAIL_NEW_MESSAGE_TRIGGER_NAME,
        account_id="acct_d5",
        conditions=[ON_THREAD],
        match=ConditionMatch.ALL,
        action=SubscriptionAction.EXECUTE,
        cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
        resolution=SubscriptionResolution.ACCOUNT,
    )


def test_the_watch_gaia_stores_is_recognised_as_its_own() -> None:
    assert _watch().is_this_watch(_own_watch())


@pytest.mark.parametrize(
    "change",
    [
        {"account_id": None},
        {"action": SubscriptionAction.NOTIFY},
        {"match": ConditionMatch.ANY},
        {"cooldown_seconds": DEFAULT_COOLDOWN_SECONDS + 1},
        {"trigger_data": {"label": "reports"}},
        {"max_fires": 1},
        {"expires_at": datetime(2026, 12, 9, tzinfo=UTC)},
        {
            "conditions": [
                ON_THREAD,
                SubscriptionCondition(
                    field_name="sender", operator=ConditionOperator.EQUALS, value="ops@tansi.in"
                ),
            ]
        },
    ],
    ids=[
        "account",
        "action",
        "match",
        "cooldown",
        "trigger_data",
        "max_fires",
        "expires_at",
        "extra_condition",
    ],
)
def test_a_watch_differing_in_one_setting_is_a_second_watch(change: dict[str, object]) -> None:
    other = _own_watch().model_copy(update=change)

    assert _watch().claims(other)
    assert not _watch().is_this_watch(other)


def test_the_same_conditions_on_another_trigger_do_not_watch_the_thread() -> None:
    on_calendar = _own_watch().model_copy(update={"trigger_name": "calendar_event_starting_soon"})

    assert not _watch().claims(on_calendar)


@pytest.mark.parametrize(
    "ref",
    [
        ExternalRef(source=ExternalRefSource.INBOX_DESK, id="gmail"),
        ExternalRef(source=ExternalRefSource.APP_LEARNER, id="connected_apps"),
    ],
    ids=["inbox-desk", "app-learner"],
)
def test_a_standing_todo_keeps_no_ref_watch(ref: ExternalRef) -> None:
    assert ref_watch(ref) is None
