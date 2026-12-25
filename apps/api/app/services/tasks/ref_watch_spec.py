"""What tells that an outside object a task is about has changed."""

from typing import NamedTuple, assert_never

from app.constants.triggers import (
    GMAIL_EMAIL_SENT_TRIGGER_NAME,
    GMAIL_NEW_MESSAGE_TRIGGER_NAME,
)
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.trigger_subscription_models import (
    ConditionOperator,
    SubscriptionCondition,
)


class RefWatch(NamedTuple):
    """How to see an outside object change: what an event must match, and its triggers."""

    conditions: tuple[SubscriptionCondition, ...]
    trigger_names: tuple[str, ...]
    # The one account the object lives in; None watches every account.
    account_id: str | None = None


def on_mail_thread(thread_id: str) -> SubscriptionCondition:
    """Return what every message on a mail thread meets."""
    return SubscriptionCondition(
        field_name="thread_id", operator=ConditionOperator.EQUALS, value=thread_id
    )


def ref_watch(ref: ExternalRef) -> RefWatch | None:
    """Say what to watch for ref: a thread both ways; what runs on its own has none."""
    match ref.source:
        case ExternalRefSource.GMAIL_THREAD:
            return RefWatch(
                (on_mail_thread(ref.id),),
                (GMAIL_NEW_MESSAGE_TRIGGER_NAME, GMAIL_EMAIL_SENT_TRIGGER_NAME),
                ref.account,
            )
        case (
            ExternalRefSource.INBOX_DESK
            | ExternalRefSource.APP_LEARNER
            | ExternalRefSource.MAIL_QUESTION
        ):
            return None
    assert_never(ref.source)  # pragma: no mutate — unreachable while every source has a case
