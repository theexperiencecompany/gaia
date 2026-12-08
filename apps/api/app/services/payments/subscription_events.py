"""The one writer of a subscription's local state.

Every source of a billing change — Dodo's webhooks, the user's own cancel
request, payment verification reconciling against Dodo when the webhook never
landed — is reduced to a SubscriptionEvent and applied here. Nothing else
writes status, billing dates, the plan-cache drop, subscription:* analytics,
or workflow pause/resume and the resume of paywall-paused reminders and todos — three call sites each doing their own version is
how a recovered subscription was left lapsed and a replayed webhook
double-counted an activation.

The rules, in order: an event older than the row's last applied one is stale
and ignored; an event that changes nothing writes and captures nothing; what
changed decides the side effects — a status crossing into active restores the
workflows, leaving it pauses them, and each analytics event fires once per
transition.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from functools import partial
import inspect

from app.constants.log_tags import LogTag
from app.constants.payments import (
    PAID_PERSON_SYNC_TASK,
    SUBSCRIPTION_WORKFLOW_SYNC_TASK,
    SubscriptionWorkflowSync,
)
from app.db.repositories.errors import RepositoryError
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import UnitOfWork, unit_of_work
from app.models.payment_models import (
    PlanType,
    SubscriptionDocument,
    SubscriptionStatus,
    SubscriptionUpdate,
)
from app.models.webhook_models import DodoSubscriptionData
from app.services.analytics_service import identify_user, track_subscription_event
from app.services.email import send_pro_subscription_email
from app.services.payments.plan_cache import invalidate_plan_cache
from app.services.payments.revenue_properties import subscription_revenue_properties
from app.utils.money import to_major_units
from app.utils.redis_utils import RedisPoolManager
from app.utils.timezone import as_utc
from app.utils.user_display import display_first_name
from app.workers.queue import enqueue_worker_job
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


@dataclass(frozen=True)
class SubscriptionEvent:
    """One reported change.

    occurred_at is the source's clock (Dodo's event timestamp, or the moment
    Dodo answered a direct call), which is what orders it against the row.
    """

    kind: SubscriptionEventKind
    occurred_at: datetime
    data: DodoSubscriptionData


class SubscriptionEventOutcome(StrEnum):
    """What applying the event did — the caller maps this to its own reply."""

    CREATED = "created"
    APPLIED = "applied"
    UNCHANGED = "unchanged"
    STALE = "stale"
    NO_ROW = "no_row"
    NO_OWNER = "no_owner"


@dataclass(frozen=True)
class SubscriptionEventResult:
    """user_id is None exactly when nothing was written for nobody."""

    outcome: SubscriptionEventOutcome
    user_id: str | None


async def _queue_retry(task: str, *args: str, **context: str) -> None:
    """Hand a post-write step that did not finish to the worker, which owns the retries.

    Dodo's own retry cannot recover it: the row already carries the reported
    status, so a redelivery reduces to UNCHANGED and never reaches the step
    again. The job id is the task and its arguments, so a second billing event
    owing the same step collapses onto the one already queued.
    """
    try:
        pool = await RedisPoolManager.get_pool()
        await enqueue_worker_job(pool, task, *args, _job_id=":".join((task, *args)))
    except Exception as e:
        # Nothing is left to fall back on, so this line is the only trace the
        # unfinished step leaves.
        log.error(
            f"{LogTag.PAYMENT} Billing retry could not be queued",
            task=task,
            error=str(e),
            error_type=type(e).__name__,
            **context,
        )


async def _queue_workflow_sync(user_id: str, sync: SubscriptionWorkflowSync) -> None:
    await _queue_retry(
        SUBSCRIPTION_WORKFLOW_SYNC_TASK,
        user_id,
        sync.value,
        user_id=user_id,
        workflow_sync=sync.value,
    )


async def queue_inbox_desk_safely(user_id: str) -> None:
    """Queue the Inbox desk for a newly paying user; the worker retries it until it holds.

    Never raises, for the same reason as reactivate_workflows_safely.
    """
    # Deferred import: the same app.decorators cycle as reactivate_workflows_safely.
    from app.services.todos.inbox_desk import (  # noqa: PLC0415  # real cycle through app.decorators, see reactivate_workflows_safely
        queue_inbox_desk_provision,
    )

    try:
        await queue_inbox_desk_provision(user_id)
    except Exception as e:
        # Nothing retries an unqueued job: scripts/provision_inbox_desks.py opens the desk.
        log.error(
            f"{LogTag.PAYMENT} Inbox desk provisioning could not be queued",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )


async def reactivate_workflows_safely(user_id: str) -> None:
    """Turn a user's paused automation back on once they're paid again.

    Never raises — a workflow-reactivation failure must not turn an
    otherwise-successful billing webhook into a "failed" result Dodo retries.
    It is queued for the worker instead, because that retry would not redo it.
    """
    # Deferred import: breaks a circular dependency. `app.decorators.entitlements`
    # imports `payment_service`, which imports this module; a top-level import
    # would drag the whole workflow/triggers/composio stack into that chain.
    from app.services.workflow.subscription_pause import (  # noqa: PLC0415  # real cycle through app.decorators, see above
        reactivate_workflows_for_restored_subscription,
    )

    try:
        await reactivate_workflows_for_restored_subscription(user_id)
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Failed to reactivate workflows for restored subscription",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
        await _queue_workflow_sync(user_id, SubscriptionWorkflowSync.RESUME)


async def deactivate_workflows_safely(user_id: str) -> None:
    """Turn off this user's automation once they're no longer paid.

    Never raises — see reactivate_workflows_safely.
    """
    from app.services.workflow.subscription_pause import (  # noqa: PLC0415  # real cycle through app.decorators, see reactivate_workflows_safely
        deactivate_workflows_for_lapsed_subscription,
    )

    try:
        await deactivate_workflows_for_lapsed_subscription(user_id)
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Failed to deactivate workflows for lapsed subscription",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
        await _queue_workflow_sync(user_id, SubscriptionWorkflowSync.PAUSE)


async def resume_paywall_pauses_safely(user_id: str) -> None:
    """Resume the reminders and tracked todos paused because this user was not paid.

    Never raises — see reactivate_workflows_safely. What could not resume is
    queued for the worker, the same retry a workflow resume gets.
    """
    from app.services.workflow.subscription_pause import (  # noqa: PLC0415  # real cycle through app.decorators, see reactivate_workflows_safely
        resume_paywall_paused_automation,
    )

    try:
        await resume_paywall_paused_automation(user_id)
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Failed to resume paywall-paused automation",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
        await _queue_workflow_sync(user_id, SubscriptionWorkflowSync.RESUME_PAUSED)


async def send_welcome_email_safely(user_id: str) -> None:
    """Welcome the new subscriber. Never raises — see reactivate_workflows_safely."""
    try:
        user = await user_repository.get(user_id)
        if user and user.email:
            await send_pro_subscription_email(
                user_name=display_first_name(user) or "User",
                user_email=user.email,
                user_id=user_id,
            )
            # The address is what was mailed, not what is logged: a log line
            # carries ids, counts and enums, never the PII itself.
            log.info(f"{LogTag.PAYMENT} Welcome email sent", user_id=user_id)
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Failed to send welcome email",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )


async def resolve_subscription_owner(sub_data: DodoSubscriptionData) -> str | None:
    """Return the GAIA user this subscription belongs to.

    Checkout stamps the user id into metadata; the customer email is the
    fallback for sessions minted before that (or created in Dodo's dashboard).
    Callers acting on a client-supplied subscription id must compare this
    against the authenticated user before activating anything.
    """
    if sub_data.metadata.user_id:
        return sub_data.metadata.user_id

    user = await user_repository.get_by_email(sub_data.customer.email)
    return str(user.id) if user else None


def _active_state(data: DodoSubscriptionData) -> SubscriptionUpdate:
    """Active with the billing dates the event carries.

    A date is set only when the event carries it: the repository writes only the
    update's set fields, so a date the event omits must stay out of the update
    rather than write null over the stored value.
    """
    desired = SubscriptionUpdate(status=SubscriptionStatus.ACTIVE)
    if data.next_billing_date is not None:
        desired.next_billing_date = data.next_billing_date
    if data.previous_billing_date is not None:
        desired.previous_billing_date = data.previous_billing_date
    if data.discount_id is not None:
        desired.discount_id = data.discount_id
    return desired


def _cancelled_state(data: DodoSubscriptionData) -> SubscriptionUpdate:
    """Build the update for a cancel: scheduled cancels keep Pro until expiry.

    A cancel scheduled for period end keeps the user on Pro until
    subscription.expired; only an immediate cancel drops the status now. The
    payload's own status is never trusted here — a scheduled cancel reporting
    "cancelled" would downgrade early.
    """
    desired = SubscriptionUpdate(cancel_at_next_billing_date=data.cancel_at_next_billing_date)
    if not data.cancel_at_next_billing_date:
        desired.status = SubscriptionStatus.CANCELLED
    if data.cancelled_at:
        desired.cancelled_at = data.cancelled_at
    if data.next_billing_date is not None:
        desired.next_billing_date = data.next_billing_date
    return desired


def _lapsed_state(status: SubscriptionStatus, _data: DodoSubscriptionData) -> SubscriptionUpdate:
    return SubscriptionUpdate(status=status)


def _plan_changed_state(data: DodoSubscriptionData) -> SubscriptionUpdate:
    return SubscriptionUpdate(
        product_id=data.product_id,
        quantity=data.quantity,
        recurring_pre_tax_amount=data.recurring_pre_tax_amount,
    )


# What each event kind says the row should now have.
DESIRED_STATE: dict[SubscriptionEventKind, Callable[[DodoSubscriptionData], SubscriptionUpdate]] = {
    SubscriptionEventKind.ACTIVATED: _active_state,
    SubscriptionEventKind.RENEWED: _active_state,
    SubscriptionEventKind.CANCELLED: _cancelled_state,
    SubscriptionEventKind.EXPIRED: partial(_lapsed_state, SubscriptionStatus.EXPIRED),
    SubscriptionEventKind.FAILED: partial(_lapsed_state, SubscriptionStatus.FAILED),
    SubscriptionEventKind.ON_HOLD: partial(_lapsed_state, SubscriptionStatus.ON_HOLD),
    SubscriptionEventKind.PLAN_CHANGED: _plan_changed_state,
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
    match event.kind:
        case SubscriptionEventKind.ACTIVATED if changes.status == SubscriptionStatus.ACTIVE.value:
            revenue = subscription_revenue_properties(data)
            track_subscription_event(
                UserId(user_id),
                SubscriptionActivated(
                    subscription_id=data.subscription_id,
                    plan_name="Pro",
                    product_id=data.product_id,
                    billing_interval=data.payment_frequency_interval,
                    amount=float(to_major_units(data.recurring_pre_tax_amount, data.currency)),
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
                    subscription_id=data.subscription_id,
                    product_id=data.product_id,
                    billing_interval=data.payment_frequency_interval,
                ),
            )
        case SubscriptionEventKind.EXPIRED if "status" in changes.model_fields_set:
            track_subscription_event(
                UserId(user_id),
                SubscriptionExpired(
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
                    subscription_id=data.subscription_id,
                    status="failed" if event.kind is SubscriptionEventKind.FAILED else "on_hold",
                    product_id=data.product_id,
                    billing_interval=data.payment_frequency_interval,
                ),
            )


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


async def sync_paid_person_properties(user_id: str, dodo_subscription_id: str) -> None:
    """Set the person's paid state as it stands now: the user's active subscription, else the changed row.

    The person is the user, so another subscription still active outranks the
    one this change lapsed. Raises RepositoryError when a read fails, for the
    caller to retry; a changed row that is gone is logged, since no retry brings it back.
    """
    current = await subscription_repository.get_active_for_user(
        user_id
    ) or await subscription_repository.get_by_dodo_id(dodo_subscription_id)
    if current is None:
        log.error(
            f"{LogTag.PAYMENT} Paid person properties not synced: the row is gone",
            subscription_id=dodo_subscription_id,
            user_id=user_id,
        )
        return
    identify_user(
        UserId(user_id),
        paid_person_properties(
            SubscriptionStatus(current.status),
            cancel_at_period_end=bool(current.cancel_at_next_billing_date),
        ),
    )


async def _sync_paid_person_properties(
    user_id: str, dodo_subscription_id: str, changes: SubscriptionUpdate
) -> None:
    """Re-set the person's paid state when the write moved it, from the row as it stands now.

    Read after the write rather than taken from this event's snapshot: a newer
    delivery may have landed meanwhile, and its state is the one to keep. The
    billing write already committed, so a failed read becomes worker retries.
    """
    if not {"status", "cancel_at_next_billing_date"} & changes.model_fields_set:
        return
    try:
        await sync_paid_person_properties(user_id, dodo_subscription_id)
    except RepositoryError:
        await _queue_retry(
            PAID_PERSON_SYNC_TASK,
            user_id,
            dodo_subscription_id,
            user_id=user_id,
            subscription_id=dodo_subscription_id,
        )


async def _create_row(event: SubscriptionEvent, uow: UnitOfWork) -> SubscriptionEventResult:
    data = event.data
    user_id = await resolve_subscription_owner(data)
    if not user_id:
        log.error(
            f"{LogTag.PAYMENT} User not found for subscription",
            subscription_id=data.subscription_id,
        )
        return SubscriptionEventResult(SubscriptionEventOutcome.NO_OWNER, None)

    now = datetime.now(UTC)
    await subscription_repository.create(
        SubscriptionDocument(
            dodo_subscription_id=data.subscription_id,
            user_id=user_id,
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
            last_event_at=event.occurred_at,
            created_at=now,
            updated_at=now,
        )
    )
    uow.after_commit(partial(_after_activation, event, user_id))
    log.info(f"{LogTag.PAYMENT} Subscription activated", subscription_id=data.subscription_id)
    return SubscriptionEventResult(SubscriptionEventOutcome.CREATED, user_id)


async def _run_every_step(*steps: Callable[[], Awaitable[None] | None]) -> None:
    """Run each step in order even after one raised, then raise the failures together.

    The unit logs the group and every effect still ran: a raise in the cache drop or the
    analytics call must not skip the workflow pause the lapse owes.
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
    """Fire what a newly created subscription owes, once it committed."""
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
        partial(send_welcome_email_safely, user_id),
        partial(reactivate_workflows_safely, user_id),
        partial(resume_paywall_pauses_safely, user_id),
        partial(queue_inbox_desk_safely, user_id),
    )


async def apply_subscription_event(event: SubscriptionEvent) -> SubscriptionEventResult:
    """Bring the local row in line with event and fire what the change owes once it commits.

    Runs in the caller's unit of work (the webhook's, with its claim) or in one of its own.
    Only an ACTIVATED event may create a row: it is the one that carries a subscription GAIA
    has not seen. Every other kind needs the row to exist, and answers NO_ROW when it does
    not, so the caller can decide whether the activation may still be on its way.
    """
    async with unit_of_work() as uow:
        return await _apply(event, uow)


async def _apply(event: SubscriptionEvent, uow: UnitOfWork) -> SubscriptionEventResult:
    data = event.data
    row = await subscription_repository.get_by_dodo_id(data.subscription_id)
    if row is None:
        if event.kind is SubscriptionEventKind.ACTIVATED:
            return await _create_row(event, uow)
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
            row_last_event_at=as_utc(row.last_event_at).strftime(EVENT_TIME_FORMAT),
        )
        return SubscriptionEventResult(SubscriptionEventOutcome.STALE, row.user_id)

    changes = _changes(row, DESIRED_STATE[event.kind](event.data))
    if not changes.model_fields_set:
        log.info(
            f"{LogTag.PAYMENT} Subscription already in the reported state",
            event_kind=event.kind.value,
            subscription_id=data.subscription_id,
            subscription_status=row.status,
        )
        return SubscriptionEventResult(SubscriptionEventOutcome.UNCHANGED, row.user_id)

    # The staleness rule again, as a condition on the write: row is a snapshot, and
    # a second delivery can apply a newer event between that read and this write.
    # Matching on the id alone would let this older patch land on top of it.
    if not await subscription_repository.apply_update_by_dodo_id(
        data.subscription_id,
        changes.model_copy(update={"last_event_at": event.occurred_at}),
        if_not_newer_than=event.occurred_at,
    ):
        log.warning(
            f"{LogTag.PAYMENT} Stale subscription event ignored at write time",
            event_kind=event.kind.value,
            subscription_id=data.subscription_id,
            event_at=event.occurred_at.strftime(EVENT_TIME_FORMAT),
        )
        return SubscriptionEventResult(SubscriptionEventOutcome.STALE, row.user_id)
    uow.after_commit(partial(_after_transition, event, row.user_id, changes))

    log.info(
        f"{LogTag.PAYMENT} Subscription event applied",
        event_kind=event.kind.value,
        subscription_id=data.subscription_id,
        changed_fields=sorted(changes.model_fields_set),
    )
    return SubscriptionEventResult(SubscriptionEventOutcome.APPLIED, row.user_id)


async def _after_transition(
    event: SubscriptionEvent, user_id: str, changes: SubscriptionUpdate
) -> None:
    """Fire what an applied change owes once it committed: the cache drop, analytics, automation."""
    automation: tuple[Callable[[], Awaitable[None]], ...]
    if changes.status == SubscriptionStatus.ACTIVE.value:
        automation = (
            partial(reactivate_workflows_safely, user_id),
            partial(resume_paywall_pauses_safely, user_id),
            partial(queue_inbox_desk_safely, user_id),
        )
    elif changes.status in LAPSED_STATUSES:
        automation = (partial(deactivate_workflows_safely, user_id),)
    else:
        automation = ()
    await _run_every_step(
        partial(invalidate_plan_cache, user_id),
        partial(_capture_transition, event, user_id, changes),
        *automation,
        partial(_sync_paid_person_properties, user_id, event.data.subscription_id, changes),
    )
