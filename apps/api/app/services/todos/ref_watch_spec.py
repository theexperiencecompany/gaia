"""The one watch a todo about an outside object keeps on it, owned by GAIA rather than any run."""

from typing import NamedTuple, assert_never

from app.constants.triggers import (
    DEFAULT_COOLDOWN_SECONDS,
    GMAIL_EMAIL_SENT_TRIGGER_NAME,
    GMAIL_NEW_MESSAGE_TRIGGER_NAME,
)
from app.models.todo_models import ExternalRef, ExternalRefSource
from app.models.trigger_subscription_models import (
    ConditionMatch,
    ConditionOperator,
    SubscriptionAction,
    SubscriptionCondition,
    TriggerSubscription,
)


class RefWatch(NamedTuple):
    """How to see an outside object change: what an event must match, its triggers, its window."""

    conditions: tuple[SubscriptionCondition, ...]
    trigger_names: tuple[str, ...]
    window_seconds: int
    # The one account the object lives in; None watches every account.
    account_id: str | None = None

    def covers(self, subscription: TriggerSubscription) -> bool:
        """Whether subscription already fires on every event this watch needs."""
        return (
            subscription.trigger_name in self.trigger_names
            and set(self.conditions) <= set(subscription.conditions)
            and subscription.account_id == self.account_id
        )

    def claims(self, subscription: TriggerSubscription) -> bool:
        """Whether subscription would watch this object, on one of its triggers."""
        return subscription.trigger_name in self.trigger_names and set(self.conditions) <= set(
            subscription.conditions
        )

    def is_this_watch(self, subscription: TriggerSubscription) -> bool:
        """Whether subscription is exactly the watch GAIA keeps on the object."""
        return (
            self.claims(subscription)
            and set(subscription.conditions) == set(self.conditions)
            and subscription.account_id == self.account_id
            and subscription.action is SubscriptionAction.EXECUTE
            and subscription.match is ConditionMatch.ALL
            and subscription.cooldown_seconds == self.window_seconds
            and not subscription.trigger_data
            and subscription.gate is None
            and subscription.max_fires is None
            and subscription.expires_at is None
        )


def ref_watch(ref: ExternalRef) -> RefWatch | None:
    """Say what to watch for ref: a thread both ways; desk, app learner, calendar spawner and proposals run on their own, so none."""
    match ref.source:
        case ExternalRefSource.GMAIL_THREAD:
            on_thread = SubscriptionCondition(
                field_name="thread_id", operator=ConditionOperator.EQUALS, value=ref.id
            )
            return RefWatch(
                (on_thread,),
                (GMAIL_NEW_MESSAGE_TRIGGER_NAME, GMAIL_EMAIL_SENT_TRIGGER_NAME),
                DEFAULT_COOLDOWN_SECONDS,
                ref.account,
            )
        case (
            ExternalRefSource.INBOX_DESK
            | ExternalRefSource.APP_LEARNER
            | ExternalRefSource.CALENDAR_EVENT
            | ExternalRefSource.CALENDAR_PROPOSAL
        ):
            return None
    assert_never(ref.source)  # pragma: no mutate — unreachable while every source has a case
