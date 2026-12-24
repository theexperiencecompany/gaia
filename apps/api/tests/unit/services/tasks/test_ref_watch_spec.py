"""Which stored subscription is exactly the watch GAIA keeps on a thread todo's own thread."""

import pytest

from app.constants.triggers import GMAIL_EMAIL_SENT_TRIGGER_NAME, GMAIL_NEW_MESSAGE_TRIGGER_NAME
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.trigger_subscription_models import ConditionOperator, SubscriptionCondition
from app.services.tasks.ref_watch_spec import RefWatch, ref_watch

pytestmark = pytest.mark.unit

THREAD = ExternalRef(
    source=ExternalRefSource.GMAIL_THREAD, id="18c2f0a9b7d4e611", account="acct_d5"
)
ON_THREAD = SubscriptionCondition(
    field_name="thread_id", operator=ConditionOperator.EQUALS, value=THREAD.id
)


def test_a_mail_thread_is_watched_both_ways_on_the_account_it_lives_in() -> None:
    assert ref_watch(THREAD) == RefWatch(
        conditions=(ON_THREAD,),
        trigger_names=(GMAIL_NEW_MESSAGE_TRIGGER_NAME, GMAIL_EMAIL_SENT_TRIGGER_NAME),
        account_id="acct_d5",
    )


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
