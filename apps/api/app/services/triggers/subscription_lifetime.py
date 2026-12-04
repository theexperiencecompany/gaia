"""When a trigger subscription ends: on the fire that spends its max_fires, or at its expires_at.

Fires are counted by one atomic update on the todo, so exactly one fire is the last.
The deadline is an ARQ job armed when the subscription is stored, backed by a sweep for
a job that never ran; ARQ cannot cancel it, so it rechecks the todo and does nothing
once the watch is gone.
Deleting the watch stays with unregister_subscription, which the callers invoke.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from app.constants.todos import (
    EXPIRE_TRIGGER_SUBSCRIPTION_TASK,
    SUBSCRIPTION_EXPIRED_TRIGGER,
    TRIGGER_EXPIRY_JOB_ID,
)
from app.db.repositories.todos import todo_repository
from app.models.todo_models import TodoDocument
from app.models.trigger_subscription_models import (
    SubscriptionExpiredPayload,
    TriggerOrigin,
    TriggerSubscription,
)
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.wide_events import log


@dataclass(frozen=True)
class FireClaim:
    """One fire of a subscription; counted only when the subscription has a lifetime."""

    counted: bool
    final: bool


_UNCOUNTED_FIRE = FireClaim(counted=False, final=False)


async def claim_fire(todo: TodoDocument, subscription: TriggerSubscription) -> FireClaim | None:
    """Count one fire of subscription; None when it is spent, past its deadline, or gone.

    A subscription with neither max_fires nor expires_at never ends on its own, so its fires
    are not counted and cost no write.
    """
    if subscription.max_fires is None and subscription.expires_at is None:
        return _UNCOUNTED_FIRE
    count = await todo_repository.claim_subscription_fire(
        todo.id,
        user_id=todo.user_id,
        subscription_id=subscription.id,
        max_fires=subscription.max_fires,
        now=datetime.now(UTC),
    )
    if count is None:
        log.info("todo_subscription.spent", todo_id=todo.id, subscription_id=subscription.id)
        return None
    return FireClaim(counted=True, final=count == subscription.max_fires)


async def release_fire(
    todo: TodoDocument, subscription: TriggerSubscription, claim: FireClaim
) -> None:
    """Give back a counted fire whose action failed, so the next matching event can still fire."""
    if claim.counted:
        await todo_repository.release_subscription_fire(
            todo.id, user_id=todo.user_id, subscription_id=subscription.id
        )


async def schedule_expiry(todo_id: str, subscription: TriggerSubscription) -> bool:
    """Arm the job that ends subscription at its expires_at; False when one is already armed or none is due."""
    if subscription.expires_at is None:
        return False
    pool = await RedisPoolManager.get_pool()
    job = await enqueue_worker_job(
        pool,
        EXPIRE_TRIGGER_SUBSCRIPTION_TASK,
        todo_id,
        subscription.id,
        _job_id=TRIGGER_EXPIRY_JOB_ID.format(subscription_id=subscription.id),
        _defer_until=subscription.expires_at,
    )
    return job is not None


def due_expiry(
    todo: TodoDocument | None, subscription_id: str, now: datetime
) -> TriggerSubscription | None:
    """Return the subscription an expiry job should end now, or None when the job is stale.

    Stale: the todo is gone or completed, or the watch is gone or not yet past its deadline.
    """
    if todo is None or todo.completed:
        return None
    subscription = next((s for s in todo.trigger_subscriptions if s.id == subscription_id), None)
    if subscription is None or not subscription.expired(now):
        return None
    return subscription


def expiry_origin(subscription: TriggerSubscription, expired_at: datetime) -> TriggerOrigin:
    """Build the wake of a todo whose subscription expired at expired_at without firing."""
    return TriggerOrigin(
        subscription_id=subscription.id,
        trigger_name=SUBSCRIPTION_EXPIRED_TRIGGER,
        payload=SubscriptionExpiredPayload(
            trigger_name=subscription.trigger_name,
            conditions=subscription.conditions_text,
            expired_at=expired_at,
        ).model_dump(mode="json"),
    )
