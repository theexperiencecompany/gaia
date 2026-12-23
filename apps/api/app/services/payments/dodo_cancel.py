"""End subscriptions with Dodo now: a held one Apple replaced, or every one of a leaving user."""

import asyncio
from datetime import UTC, datetime

from app.constants.log_tags import LogTag
from app.db.repositories.subscriptions import subscription_repository
from app.models.payment_models import Seller, SubscriptionDocument, SubscriptionStatus
from app.models.webhook_models import DodoSubscriptionData
from app.services.payments.dodo_snapshot import dodo_snapshot
from app.services.payments.payment_service import payment_service
from app.services.payments.subscription_events import (
    SubscriptionEvent,
    SubscriptionEventKind,
    apply_subscription_event,
)
from shared.py.wide_events import log

#: The statuses in which Dodo still charges, or may charge once a card works again.
CHARGEABLE_STATUSES = frozenset({SubscriptionStatus.ACTIVE, SubscriptionStatus.ON_HOLD})


async def end_dodo_subscription(subscription: SubscriptionDocument) -> None:
    """End one Dodo subscription now, not at its period's end, and record it.

    Raises when Dodo does not confirm it ended. Safe to repeat: one Dodo has already
    ended is only recorded.
    """
    dodo = payment_service.client.subscriptions
    remote = await asyncio.to_thread(dodo.retrieve, subscription.seller_id)
    if remote.status in CHARGEABLE_STATUSES:
        remote = await asyncio.to_thread(dodo.update, subscription.seller_id, status="cancelled")
    if remote.status in CHARGEABLE_STATUSES:
        raise RuntimeError(f"Dodo still has {subscription.seller_id} as {remote.status}")
    ended = DodoSubscriptionData.model_validate(
        {**remote.model_dump(mode="json"), "cancel_at_next_billing_date": False}
    )
    await apply_subscription_event(
        SubscriptionEvent(
            kind=SubscriptionEventKind.CANCELLED,
            occurred_at=datetime.now(UTC),
            data=dodo_snapshot(ended),
        )
    )
    log.info(f"{LogTag.PAYMENT} Dodo subscription ended", subscription_id=subscription.seller_id)


async def cancel_all_for_deletion(user_id: str) -> int:
    """End everything Dodo could still charge a user for, before their account goes; return how many.

    Raises when any could not be ended: deleting the account would drop the only record of it
    and leave the person billed. Apple's cannot be ended here, only by the buyer.
    """
    failures: list[Exception] = []
    ended = 0
    for subscription in await subscription_repository.list_for_user(user_id):
        if subscription.seller is not Seller.DODO or subscription.status not in CHARGEABLE_STATUSES:
            continue
        try:
            await end_dodo_subscription(subscription)
            ended += 1
        except Exception as error:  # the others must still be ended
            failures.append(error)
    if failures:
        raise ExceptionGroup("Dodo did not end every subscription", failures)
    return ended
