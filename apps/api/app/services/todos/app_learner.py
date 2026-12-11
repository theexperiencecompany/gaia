"""The app learner: one tracked todo per user, woken by each app account that connects.

Its contract is APP_LEARNER_RUN_GUIDANCE, what it learns goes to memories, and a rule it
suggests goes into the brief. This module makes sure it exists and watches, then offers it
the connect that provisioned it: that connect's own event may reach the dispatch before the
watch exists, and the watch's repeat claim lets only one of the two run it.
"""

from datetime import UTC, datetime

from app.agents.prompts.todo_prompts import APP_LEARNER_DESCRIPTION
from app.constants.todos import (
    APP_LEARNER_ACCOUNT_FIELDS,
    APP_LEARNER_EVENT_WINDOW,
    APP_LEARNER_REF_ID,
    APP_LEARNER_REPEAT_COOLDOWN,
    APP_LEARNER_TITLE,
    MAX_NEXT_CHECK_AHEAD,
    WaitingOn,
)
from app.constants.triggers import INTEGRATION_CONNECTED_TRIGGER
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.todos import todo_repository
from app.decorators.entitlements import is_paid
from app.models.integration_event_models import IntegrationConnectedPayload
from app.models.todo_models import ExternalRef, ExternalRefSource, TodoUpdate
from app.models.trigger_subscription_models import RepeatCooldown, SubscriptionAction
from app.services.analytics_service import capture
from app.services.todos.errors import ExternalRefTakenError
from app.services.tracked_todo_service import starting_canvas, tracked_todo_service
from app.services.triggers.subscription_dispatch import dispatch_to_todo
from app.services.triggers.subscription_service import register_subscription
from shared.py.analytics import UserId
from shared.py.analytics.catalog.todos import TodosAppLearnerProvisioned
from shared.py.wide_events import log

APP_LEARNER_REF = ExternalRef(source=ExternalRefSource.APP_LEARNER, id=APP_LEARNER_REF_ID)


async def provision_app_learner(user_id: str, connected: IntegrationConnectedPayload) -> None:
    """Make sure a Pro user has a learner watching app connects and hearing this one; never revive one they completed."""
    log.set_ns("app_learner", operation="provision", user_id=user_id)
    if not await is_paid(user_id):
        log.set_ns("app_learner", outcome="skipped_unpaid")
        return
    existing = await todo_repository.find_latest_by_external_ref(user_id, APP_LEARNER_REF)
    if existing is not None and existing.completed:
        log.set_ns("app_learner", outcome="stopped_by_user", todo_id=existing.id)
        return
    learner_id = existing.id if existing else await _open_learner(user_id)
    if learner_id is None:
        # A concurrent provisioning created it and the user closed it before this job read it.
        log.set_ns("app_learner", outcome="stopped_by_user")
        return
    learner = await todo_repository.get(learner_id, user_id=user_id)
    if learner is None:
        raise LookupError(f"App learner {learner_id} vanished while it was being provisioned")
    if learner.completed:
        log.set_ns("app_learner", outcome="stopped_by_user", todo_id=learner_id)
        return
    # Stores nothing when the same watch is already on the learner.
    _, _, created = await register_subscription(
        todo_id=learner_id,
        user_id=user_id,
        trigger_name=INTEGRATION_CONNECTED_TRIGGER,
        conditions=[],
        action=SubscriptionAction.EXECUTE,
        cooldown_seconds=int(APP_LEARNER_EVENT_WINDOW.total_seconds()),
        repeat_cooldown=RepeatCooldown(
            key_fields=list(APP_LEARNER_ACCOUNT_FIELDS),
            seconds=int(APP_LEARNER_REPEAT_COOLDOWN.total_seconds()),
        ),
    )
    # Registration stored the watch on a document this learner object predates; reload it so
    # the replay below can fire when the connect's own fan-out already ran and found nothing.
    learner = await todo_repository.get(learner_id, user_id=user_id)
    if learner is None:
        raise LookupError(f"App learner {learner_id} vanished while it was being provisioned")
    if learner.completed:
        # Completion landed between registration and this reload; its watch may still be
        # clearing subscriptions, and dispatch would fire a learner the user just stopped.
        log.set_ns("app_learner", outcome="stopped_by_user", todo_id=learner_id)
        return
    fired = await dispatch_to_todo(
        learner, INTEGRATION_CONNECTED_TRIGGER, None, connected.model_dump()
    )
    log.set_ns(
        "app_learner", outcome="watching", todo_id=learner_id, watch_created=created, fired=fired
    )


async def _open_learner(user_id: str) -> str | None:
    """Create the learner waiting on connects, or return the one a concurrent provisioning created.

    None when that learner is already completed: a learner the user stopped stays stopped.
    """
    try:
        created = await tracked_todo_service.create_tracked_todo(
            user_id,
            APP_LEARNER_TITLE,
            description=APP_LEARNER_DESCRIPTION,
            initial_canvas=starting_canvas(APP_LEARNER_TITLE),
            external_ref=APP_LEARNER_REF,
            delivery=WorkflowDelivery.BRIEF,
            schedule=TodoUpdate(
                waiting_on=WaitingOn.EVENT,
                scheduled_at=datetime.now(UTC) + MAX_NEXT_CHECK_AHEAD,
            ),
            reads_only_from_apps=True,
            reopen_completed=False,
        )
    except ExternalRefTakenError as taken:
        return None if taken.existing.completed else taken.existing.id
    capture(UserId(user_id), TodosAppLearnerProvisioned())
    return created.todo.id
