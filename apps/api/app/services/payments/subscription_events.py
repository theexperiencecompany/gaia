"""The one writer of a subscription's local state.

Every source of a billing change (a seller's webhooks, the user's own cancel, payment
verification asking the seller) is reduced to a SubscriptionEvent and applied here, so
nothing else writes status, billing dates, the plan-cache drop, subscription:* analytics or
the automation pause and resume: three call sites each doing their own version left a
recovered subscription lapsed and double-counted a replayed activation.

Each event holds the row while it decides, so two reports of one subscription take turns. One
older than the last the row has seen is stale and ignored; one that changes nothing moves only
the row's clock; what changed decides the side effects, once per transition. What must not be
lost (the welcome email, the automation moves, the paid-state sync) is an outbox row written in
the change's own transaction (app/services/outbox/); only the plan-cache drop and analytics run
after commit.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from functools import partial
import inspect

from app.constants.log_tags import LogTag
from app.constants.payments import SubscriptionWorkflowSync
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.plans import plan_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.outbox_models import (
    AppleEndedEmail,
    InboxDeskProvision,
    Owed,
    PaidPersonSync,
    SellerOverlap,
    SubscriptionAutomationSync,
    SubscriptionWelcomeEmail,
)
from app.models.payment_models import (
    PlanType,
    Seller,
    SubscriptionDocument,
    SubscriptionStatus,
    SubscriptionUpdate,
)
from app.models.subscription_snapshot import SubscriptionSnapshot
from app.services.analytics_service import identify_user, track_subscription_event
from app.services.payments.plan_cache import invalidate_plan_cache
from app.services.payments.revenue_properties import subscription_revenue_properties
from app.utils.timezone import as_utc
from shared.py.analytics import UserId
from shared.py.analytics.catalog.billing import (
    SubscriptionActivated,
    SubscriptionCancelled,
    SubscriptionExpired,
    SubscriptionLapsed,
    SubscriptionRenewed,
)
from shared.py.wide_events import log

EVENT_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

LAPSED_STATUSES = frozenset(
    {
        SubscriptionStatus.ON_HOLD.value,
        SubscriptionStatus.FAILED.value,
        SubscriptionStatus.EXPIRED.value,
        SubscriptionStatus.CANCELLED.value,
    }
)


class SubscriptionEventKind(StrEnum):
    """What the source says happened to the subscription."""

    ACTIVATED = "activated"
    RENEWED = "renewed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    FAILED = "failed"
    ON_HOLD = "on_hold"
    PLAN_CHANGED = "plan_changed"
    CANCEL_WITHDRAWN = "cancel_withdrawn"


@dataclass(frozen=True)
class SubscriptionEvent:
    """One reported change.

    occurred_at is the source's clock (the seller's event timestamp, or the moment
    it answered a direct call), which is what orders it against the row.
    """

    kind: SubscriptionEventKind
    occurred_at: datetime
    data: SubscriptionSnapshot


class SubscriptionEventOutcome(StrEnum):
    """What applying the event did — the caller maps this to its own reply."""

    CREATED = "created"
    APPLIED = "applied"
    UNCHANGED = "unchanged"
    STALE = "stale"
    NO_ROW = "no_row"
    NO_OWNER = "no_owner"
    UNKNOWN_PRODUCT = "unknown_product"


@dataclass(frozen=True)
class SubscriptionEventResult:
    """user_id is None exactly when nothing was written for nobody."""

    outcome: SubscriptionEventOutcome
    user_id: str | None


async def resolve_subscription_owner(data: SubscriptionSnapshot) -> str | None:
    """Return the GAIA user this subscription belongs to.

    Checkout stamps the user id into metadata; the customer email is the
    fallback for sessions minted before that (or created in Dodo's dashboard).
    Callers acting on a client-supplied subscription id must compare this
    against the authenticated user before activating anything.
    """
    if data.user_id:
        return data.user_id
    if data.payer_email is None:
        return None

    user = await user_repository.get_by_email(data.payer_email)
    return str(user.id) if user else None


def _active_state(data: SubscriptionSnapshot) -> SubscriptionUpdate:
    """Active with the billing dates the event carries.

    A date is set only when the event carries it: the repository writes only the
    update's set fields, so a date the event omits must stay out of the update
    rather than write null over the stored value.
    """
    desired = SubscriptionUpdate(status=SubscriptionStatus.ACTIVE, customer_id=data.customer_id)
    if data.seller is Seller.APPLE:
        # Bought again on a second GAIA account, it is that one's from now on.
        desired.user_id = data.user_id
    if data.next_billing_date is not None:
        desired.next_billing_date = data.next_billing_date
    if data.previous_billing_date is not None:
        desired.previous_billing_date = data.previous_billing_date
    if data.discount_id is not None:
        desired.discount_id = data.discount_id
    if data.cancel_at_next_billing_date is not None:
        # A renewal after a cancel was taken back is what tells us it no longer ends.
        desired.cancel_at_next_billing_date = data.cancel_at_next_billing_date
        desired.cancelled_at = data.cancelled_at
        desired.next_product_id = data.next_product_id
        desired.grace_until = data.grace_until
    if data.price_amount is not None:
        # The seller says what this period cost, so it is also what this period is on.
        desired.price_amount = data.price_amount
        desired.product_id = data.product_id
        desired.payment_frequency_interval = data.payment_frequency_interval
        desired.subscription_period_interval = data.subscription_period_interval
    return desired


def _cancelled_state(data: SubscriptionSnapshot) -> SubscriptionUpdate:
    """Build the update for a cancel: scheduled cancels keep Pro until expiry.

    A cancel scheduled for period end keeps the user on Pro until
    subscription.expired; only an immediate cancel drops the status now. The
    payload's own status is never trusted here — a scheduled cancel reporting
    "cancelled" would downgrade early.
    """
    is_scheduled = bool(data.cancel_at_next_billing_date)
    desired = SubscriptionUpdate(
        cancel_at_next_billing_date=is_scheduled,
        customer_id=data.customer_id,
    )
    if not is_scheduled:
        desired.status = SubscriptionStatus.CANCELLED
    if data.cancelled_at:
        desired.cancelled_at = data.cancelled_at
    if data.next_billing_date is not None:
        desired.next_billing_date = data.next_billing_date
    return desired


def _lapsed_state(status: SubscriptionStatus, data: SubscriptionSnapshot) -> SubscriptionUpdate:
    return SubscriptionUpdate(status=status, customer_id=data.customer_id)


def _plan_changed_state(data: SubscriptionSnapshot) -> SubscriptionUpdate:
    return SubscriptionUpdate(
        product_id=data.product_id,
        quantity=data.quantity,
        recurring_pre_tax_amount=data.recurring_pre_tax_amount,
        customer_id=data.customer_id,
    )


def _cancel_withdrawn_state(data: SubscriptionSnapshot) -> SubscriptionUpdate:
    """Build the update for a scheduled cancel taken back; the status never moved, so it stays out."""
    return SubscriptionUpdate(
        cancel_at_next_billing_date=False,
        cancelled_at=None,
        customer_id=data.customer_id,
    )


# What each event kind says the row should now have.
DESIRED_STATE: dict[SubscriptionEventKind, Callable[[SubscriptionSnapshot], SubscriptionUpdate]] = {
    SubscriptionEventKind.ACTIVATED: _active_state,
    SubscriptionEventKind.RENEWED: _active_state,
    SubscriptionEventKind.CANCELLED: _cancelled_state,
    SubscriptionEventKind.EXPIRED: partial(_lapsed_state, SubscriptionStatus.EXPIRED),
    SubscriptionEventKind.FAILED: partial(_lapsed_state, SubscriptionStatus.FAILED),
    SubscriptionEventKind.ON_HOLD: partial(_lapsed_state, SubscriptionStatus.ON_HOLD),
    SubscriptionEventKind.PLAN_CHANGED: _plan_changed_state,
    SubscriptionEventKind.CANCEL_WITHDRAWN: _cancel_withdrawn_state,
}


def _changes(row: SubscriptionDocument, desired: SubscriptionUpdate) -> SubscriptionUpdate:
    """Return the desired fields whose value differs from the row's, as the only set fields."""
    return SubscriptionUpdate.model_validate(
        {
            field: value
            for field, value in desired.model_dump(exclude_unset=True).items()
            if getattr(row, field) != value
        }
    )


def _is_stale(row: SubscriptionDocument, event: SubscriptionEvent) -> bool:
    last_event_at = as_utc(row.last_event_at)
    return last_event_at is not None and event.occurred_at < last_event_at


def _capture_transition(
    event: SubscriptionEvent, user_id: str, changes: SubscriptionUpdate
) -> None:
    """Fire the one analytics event this transition names, if it names one.

    Keyed on what changed, not on the event arriving: a replay changes nothing
    and fires nothing, and a cancel recorded first by the user's own request
    is not counted again when Dodo's webhook reports the same flag.
    """
    data = event.data
    if data.is_test:
        return
    match event.kind:
        case SubscriptionEventKind.ACTIVATED if changes.status == SubscriptionStatus.ACTIVE.value:
            revenue = subscription_revenue_properties(data)
            track_subscription_event(
                UserId(user_id),
                SubscriptionActivated(
                    seller=data.seller.value,
                    subscription_id=data.subscription_id,
                    plan_name="Pro",
                    product_id=data.product_id,
                    billing_interval=data.payment_frequency_interval,
                    amount=revenue.amount,
                    currency=data.currency,
                    amount_charged_pre_tax=revenue.amount_charged_pre_tax,
                    currency_charged=revenue.currency_charged,
                ),
            )
        case SubscriptionEventKind.RENEWED:
            revenue = subscription_revenue_properties(data)
            track_subscription_event(
                UserId(user_id),
                SubscriptionRenewed(
                    seller=data.seller.value,
                    subscription_id=data.subscription_id,
                    product_id=data.product_id,
                    billing_interval=data.payment_frequency_interval,
                    currency=data.currency,
                    amount_charged_pre_tax=revenue.amount_charged_pre_tax,
                    currency_charged=revenue.currency_charged,
                ),
            )
        case SubscriptionEventKind.CANCELLED if (
            changes.cancel_at_next_billing_date is True
            or changes.status == SubscriptionStatus.CANCELLED.value
        ):
            track_subscription_event(
                UserId(user_id),
                SubscriptionCancelled(
                    seller=data.seller.value,
                    subscription_id=data.subscription_id,
                    product_id=data.product_id,
                    billing_interval=data.payment_frequency_interval,
                ),
            )
        case SubscriptionEventKind.EXPIRED if "status" in changes.model_fields_set:
            track_subscription_event(
                UserId(user_id),
                SubscriptionExpired(
                    seller=data.seller.value,
                    subscription_id=data.subscription_id,
                    product_id=data.product_id,
                    billing_interval=data.payment_frequency_interval,
                ),
            )
        case SubscriptionEventKind.FAILED | SubscriptionEventKind.ON_HOLD if (
            "status" in changes.model_fields_set
        ):
            track_subscription_event(
                UserId(user_id),
                SubscriptionLapsed(
                    seller=data.seller.value,
                    subscription_id=data.subscription_id,
                    status="failed" if event.kind is SubscriptionEventKind.FAILED else "on_hold",
                    product_id=data.product_id,
                    billing_interval=data.payment_frequency_interval,
                ),
            )
        case (
            SubscriptionEventKind.ACTIVATED
            | SubscriptionEventKind.CANCELLED
            | SubscriptionEventKind.EXPIRED
            | SubscriptionEventKind.FAILED
            | SubscriptionEventKind.ON_HOLD
            | SubscriptionEventKind.PLAN_CHANGED
            | SubscriptionEventKind.CANCEL_WITHDRAWN
        ):
            pass


def paid_person_properties(
    status: SubscriptionStatus, *, cancel_at_period_end: bool
) -> dict[str, object]:
    """Return the person properties mirroring a row's paid state; a $0 discount-code subscription is a subscriber."""
    is_subscribed = status is SubscriptionStatus.ACTIVE
    return {
        "plan": (PlanType.PRO if is_subscribed else PlanType.FREE).value,
        "is_subscribed": is_subscribed,
        "subscription_status": status.value,
        "subscription_cancel_at_period_end": cancel_at_period_end,
    }


async def sync_paid_person_properties(request: PaidPersonSync) -> None:
    """Set the person's paid state as it stands now: the user's active subscription, else the changed row.

    The person is the user, so another subscription still active outranks the
    one this change lapsed. Raises RepositoryError when a read fails, for the
    caller to retry; a changed row that is gone is logged, since no retry brings it back.
    """
    current = await subscription_repository.get_active_for_user(request.user_id)
    if current is None or current.is_test_purchase:
        current = await subscription_repository.get_by_seller_id(
            request.seller, request.subscription_id
        )
    if current is None:
        log.error(
            f"{LogTag.PAYMENT} Paid person properties not synced: the row is gone",
            subscription_id=request.subscription_id,
            user_id=request.user_id,
        )
        return
    identify_user(
        UserId(request.user_id),
        paid_person_properties(
            SubscriptionStatus(current.status),
            cancel_at_period_end=bool(current.cancel_at_next_billing_date),
        ),
    )


@unit_of_work
async def _create_row(event: SubscriptionEvent) -> SubscriptionEventResult | None:
    """Write the row for a subscription GAIA has not seen; None when another report of it just did."""
    data = event.data
    # Apple's products are checked against its own list when the purchase is read.
    if (
        data.seller is Seller.DODO
        and await plan_repository.get_pro_by_product_id(data.product_id) is None
    ):
        log.error(
            f"{LogTag.PAYMENT} Subscription is for a product outside the plan catalogue",
            subscription_id=data.subscription_id,
            product_id=data.product_id,
        )
        return SubscriptionEventResult(SubscriptionEventOutcome.UNKNOWN_PRODUCT, None)

    user_id = await resolve_subscription_owner(data)
    if not user_id:
        log.error(
            f"{LogTag.PAYMENT} User not found for subscription",
            subscription_id=data.subscription_id,
        )
        return SubscriptionEventResult(SubscriptionEventOutcome.NO_OWNER, None)

    now = datetime.now(UTC)
    created = await subscription_repository.create_if_absent(
        SubscriptionDocument(
            dodo_subscription_id=data.subscription_id if data.seller is Seller.DODO else None,
            apple_original_transaction_id=data.subscription_id
            if data.seller is Seller.APPLE
            else None,
            user_id=user_id,
            customer_id=data.customer_id,
            product_id=data.product_id,
            status=SubscriptionStatus.ACTIVE,
            quantity=data.quantity,
            currency=data.currency,
            recurring_pre_tax_amount=data.recurring_pre_tax_amount,
            payment_frequency_count=data.payment_frequency_count,
            payment_frequency_interval=data.payment_frequency_interval,
            subscription_period_count=data.subscription_period_count,
            subscription_period_interval=data.subscription_period_interval,
            next_billing_date=data.next_billing_date,
            previous_billing_date=data.previous_billing_date,
            discount_id=data.discount_id,
            price_amount=data.price_amount,
            cancel_at_next_billing_date=bool(data.cancel_at_next_billing_date),
            next_product_id=data.next_product_id,
            grace_until=data.grace_until,
            is_test_purchase=data.is_test,
            last_event_at=event.occurred_at,
            created_at=now,
            updated_at=now,
        )
    )
    if created is None:
        return None
    await outbox_repository.add(_owed_by_activation(event, user_id), user_id=user_id)
    current_unit().after_commit(partial(_after_activation, event, user_id))
    log.info(f"{LogTag.PAYMENT} Subscription activated", subscription_id=data.subscription_id)
    return SubscriptionEventResult(SubscriptionEventOutcome.CREATED, user_id)


def _event_key(event: SubscriptionEvent) -> str:
    """Name the reported change an outbox row is owed for, so a replay of it owes nothing new."""
    occurred = event.occurred_at.strftime(EVENT_TIME_FORMAT)
    return f"{event.data.subscription_id}:{event.kind.value}:{occurred}"


def _owed_automation(event: SubscriptionEvent, user_id: str, status: str | None) -> list[Owed]:
    """Return the effects that move the user's automation the way a status change says.

    Owed in the change's own unit, so they commit with it or not at all, and the drain
    retries each until it holds; a Dodo redelivery would not, since it reads as unchanged.
    """
    key = _event_key(event)
    if status == SubscriptionStatus.ACTIVE.value:
        return [
            *(
                Owed(
                    payload=SubscriptionAutomationSync(user_id=user_id, sync=sync),
                    key=f"{key}:{sync.value}",
                )
                for sync in (
                    SubscriptionWorkflowSync.RESUME,
                    SubscriptionWorkflowSync.RESUME_PAUSED,
                )
            ),
            Owed(payload=InboxDeskProvision(user_id=user_id), key=key),
        ]
    if status in LAPSED_STATUSES:
        pause = SubscriptionWorkflowSync.PAUSE
        return [
            Owed(
                payload=SubscriptionAutomationSync(user_id=user_id, sync=pause),
                key=f"{key}:{pause.value}",
            )
        ]
    return []


def _owed_by_activation(event: SubscriptionEvent, user_id: str) -> list[Owed]:
    """Return what a newly created subscription owes: its automation, and the welcome when it was paid for."""
    owed = _owed_automation(event, user_id, SubscriptionStatus.ACTIVE.value)
    if event.data.is_test:
        return owed
    subscription_id = event.data.subscription_id
    welcome = SubscriptionWelcomeEmail(user_id=user_id, subscription_id=subscription_id)
    return [
        Owed(payload=welcome, key=subscription_id),
        *owed,
        Owed(payload=SellerOverlap(user_id=user_id), key=_event_key(event)),
    ]


def _owed_by_transition(
    event: SubscriptionEvent, user_id: str, changes: SubscriptionUpdate
) -> list[Owed]:
    """Return what an applied change owes: its automation, and the paid state it moved."""
    owed = _owed_automation(event, user_id, changes.status)
    if event.data.is_test:
        return owed
    if changes.status == SubscriptionStatus.ACTIVE.value:
        owed.append(Owed(payload=SellerOverlap(user_id=user_id), key=_event_key(event)))
    if event.data.seller is Seller.APPLE and changes.status == SubscriptionStatus.EXPIRED.value:
        ended = AppleEndedEmail(user_id=user_id, subscription_id=event.data.subscription_id)
        owed.append(Owed(payload=ended, key=_event_key(event)))
    if {"status", "cancel_at_next_billing_date"} & changes.model_fields_set:
        paid = PaidPersonSync(
            user_id=user_id, seller=event.data.seller, subscription_id=event.data.subscription_id
        )
        owed.append(Owed(payload=paid, key=_event_key(event)))
    return owed


async def _run_every_step(*steps: Callable[[], Awaitable[None] | None]) -> None:
    """Run each step in order even after one raised, then raise the failures together.

    The unit logs the group and every effect still ran: a raise in the cache drop must not
    skip the analytics the change owes.
    """
    failures: list[Exception] = []
    for step in steps:
        try:
            outcome = step()
            if inspect.isawaitable(outcome):
                await outcome
        except Exception as e:
            failures.append(e)
    if failures:
        raise ExceptionGroup("subscription side effects failed", failures)


async def _after_activation(event: SubscriptionEvent, user_id: str) -> None:
    """Drop the plan cache and fire the analytics a newly created subscription owes, once it committed."""
    if event.data.is_test:
        await invalidate_plan_cache(user_id)
        return
    await _run_every_step(
        partial(
            _capture_transition,
            event,
            user_id,
            SubscriptionUpdate(status=SubscriptionStatus.ACTIVE),
        ),
        partial(
            identify_user,
            UserId(user_id),
            paid_person_properties(SubscriptionStatus.ACTIVE, cancel_at_period_end=False),
        ),
        partial(invalidate_plan_cache, user_id),
    )


@unit_of_work
async def apply_subscription_event(event: SubscriptionEvent) -> SubscriptionEventResult:
    """Bring the local row in line with event and fire what the change owes once it commits.

    Runs in the caller's unit of work (the webhook's, with its claim) or in one of its own.
    Only an ACTIVATED event may create a row: it is the one that carries a subscription GAIA
    has not seen. Every other kind needs the row to exist, and answers NO_ROW when it does
    not, so the caller can decide whether the activation may still be on its way.
    """
    data = event.data
    row = await subscription_repository.get_by_seller_id(
        data.seller, data.subscription_id, lock=True
    )
    if row is None and event.kind is SubscriptionEventKind.ACTIVATED:
        created = await _create_row(event)
        if created is not None:
            return created
        # The webhook and the payment's own confirmation arrive together: the other one won.
        row = await subscription_repository.get_by_seller_id(
            data.seller, data.subscription_id, lock=True
        )
    if row is None:
        # Whether a missing row is an error is the caller's call: it may still be on its way.
        log.set_ns(
            "payment",
            subscription_outcome=SubscriptionEventOutcome.NO_ROW.value,
            event_kind=event.kind.value,
            subscription_id=data.subscription_id,
        )
        return SubscriptionEventResult(SubscriptionEventOutcome.NO_ROW, None)

    if _is_stale(row, event):
        log.warning(
            f"{LogTag.PAYMENT} Stale subscription event ignored",
            event_kind=event.kind.value,
            subscription_id=data.subscription_id,
            event_at=event.occurred_at.strftime(EVENT_TIME_FORMAT),
            # Guarded by ``_is_stale``: a row with no last event is never stale.
            row_last_event_at=as_utc(row.last_event_at).strftime(EVENT_TIME_FORMAT)
            if row.last_event_at is not None
            else None,
        )
        return SubscriptionEventResult(SubscriptionEventOutcome.STALE, row.user_id)

    changes = _changes(row, DESIRED_STATE[event.kind](event.data))
    if not changes.model_fields_set:
        # Without this, an older event arriving next would look newer than the row and win.
        await subscription_repository.apply_update_by_seller_id(
            data.seller,
            data.subscription_id,
            SubscriptionUpdate(last_event_at=event.occurred_at),
            if_not_newer_than=event.occurred_at,
        )
        log.info(
            f"{LogTag.PAYMENT} Subscription already in the reported state",
            event_kind=event.kind.value,
            subscription_id=data.subscription_id,
            subscription_status=row.status,
        )
        return SubscriptionEventResult(SubscriptionEventOutcome.UNCHANGED, row.user_id)

    owner = changes.user_id or row.user_id
    # The staleness rule again, as a condition on the write itself.
    applied = await subscription_repository.apply_update_by_seller_id(
        data.seller,
        data.subscription_id,
        changes.model_copy(update={"last_event_at": event.occurred_at}),
        if_not_newer_than=event.occurred_at,
    )
    if applied:
        await outbox_repository.add(_owed_by_transition(event, owner, changes), user_id=owner)
    if not applied:
        log.warning(
            f"{LogTag.PAYMENT} Stale subscription event ignored at write time",
            event_kind=event.kind.value,
            subscription_id=data.subscription_id,
            event_at=event.occurred_at.strftime(EVENT_TIME_FORMAT),
        )
        return SubscriptionEventResult(SubscriptionEventOutcome.STALE, row.user_id)
    current_unit().after_commit(partial(_after_transition, event, owner, changes))

    log.info(
        f"{LogTag.PAYMENT} Subscription event applied",
        event_kind=event.kind.value,
        subscription_id=data.subscription_id,
        changed_fields=sorted(changes.model_fields_set),
    )
    return SubscriptionEventResult(SubscriptionEventOutcome.APPLIED, owner)


async def _after_transition(
    event: SubscriptionEvent, user_id: str, changes: SubscriptionUpdate
) -> None:
    """Drop the plan cache and fire the analytics an applied change owes, once it committed."""
    await _run_every_step(
        partial(invalidate_plan_cache, user_id),
        partial(_capture_transition, event, user_id, changes),
    )
