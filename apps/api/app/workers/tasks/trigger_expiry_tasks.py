"""ARQ tasks: end a tracked todo's trigger subscription at its expires_at, and re-arm a lost one.

A watch that never fired wakes its todo, so the run can tell the user the thing
never happened; one that fired at least once ends quietly. The wake is queued
before the delete, under one job id per subscription, so a rerun after a failed
delete queues nothing twice and a failed queue never leaves a deleted, silent watch.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import cast

from app.constants.todos import (
    EXECUTE_TRACKED_TODO_TASK,
    TRIGGER_EXPIRY_RUN_JOB_ID,
    TRIGGER_EXPIRY_SWEEP_GRACE,
    TRIGGER_EXPIRY_SWEEP_LIMIT,
)
from app.db.repositories.todos import todo_repository
from app.services.analytics_service import capture
from app.services.triggers.subscription_lifetime import due_expiry, expiry_origin, schedule_expiry
from app.services.triggers.subscription_service import unregister_subscription
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.catalog.todos import TodosTriggerExpired
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.wide_events import log


async def expire_trigger_subscription(
    ctx: Mapping[str, object],  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    todo_id: str,
    subscription_id: str,
) -> str:
    """End the subscription once its deadline has passed, waking the todo when it never fired."""
    log.set(
        component="trigger_subscription",
        operation="expire",
        todo_id=todo_id,
        subscription_id=subscription_id,
    )
    with analytics_context(worker_context(Trigger.SCHEDULE)):
        todo = await todo_repository.get_by_id(todo_id)
        subscription = due_expiry(todo, subscription_id, datetime.now(UTC))
        if todo is None or subscription is None:
            log.set_ns("trigger_expiry", outcome="stale")
            return f"stale:{subscription_id}"
        # Set by construction: due_expiry returns only a watch past its deadline.
        expired_at = cast(datetime, subscription.expires_at)
        fired = subscription.fire_count > 0
        if not fired:
            pool = await RedisPoolManager.get_pool()
            await enqueue_worker_job(
                pool,
                EXECUTE_TRACKED_TODO_TASK,
                todo_id,
                expiry_origin(subscription, expired_at),
                _job_id=TRIGGER_EXPIRY_RUN_JOB_ID.format(subscription_id=subscription_id),
            )
        removed = await unregister_subscription(
            todo_id, todo.user_id, subscription_id, reason="its deadline passed"
        )
        if removed is not None:
            capture(
                UserId(todo.user_id),
                TodosTriggerExpired(
                    fired=fired,
                    fire_count=subscription.fire_count,
                    max_fires=subscription.max_fires,
                ),
            )
    outcome = "ended" if fired else "woke"
    log.set_ns("trigger_expiry", outcome=outcome, fire_count=subscription.fire_count)
    return f"{outcome}:{subscription_id}"


async def safety_net_expire_trigger_subscriptions(_ctx: Mapping[str, object]) -> str:
    """Re-arm the expiry of every subscription past its deadline whose own job never ended it."""
    before = datetime.now(UTC) - TRIGGER_EXPIRY_SWEEP_GRACE
    todos = await todo_repository.list_with_expired_subscriptions(
        before=before, limit=TRIGGER_EXPIRY_SWEEP_LIMIT
    )
    armed = 0
    for todo in todos:
        for subscription in todo.trigger_subscriptions:
            if subscription.expired(before) and await schedule_expiry(todo.id, subscription):
                armed += 1
    log.set_ns("trigger_expiry", sweep_todos=len(todos), sweep_armed=armed)
    return f"armed:{armed}"
