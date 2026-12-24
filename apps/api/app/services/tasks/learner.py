"""The app learner: one task per user, woken by each app account that connects.

Its contract is APP_LEARNER_RUN_GUIDANCE and what it learns goes to memories. The connect that
made it is offered to it here: that connect's own event may have gone out before it existed, and
its hold on repeats lets only one of the two run it.
"""

from datetime import UTC, datetime

from app.agents.prompts.app_learner_prompts import APP_LEARNER_DESCRIPTION
from app.constants.task_work import (
    APP_LEARNER_ACCOUNT_FIELDS,
    APP_LEARNER_REF_ID,
    APP_LEARNER_REPEAT_COOLDOWN,
    APP_LEARNER_TITLE,
)
from app.constants.tasks import TaskAssignee, TaskDelivery, TaskDocumentKind, TaskOrigin
from app.constants.triggers import INTEGRATION_CONNECTED_TRIGGER
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.decorators.entitlements import is_paid
from app.models.app_event_models import AppEvent
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.integration_event_models import IntegrationConnectedPayload
from app.models.task_models import TaskExtras
from app.models.trigger_subscription_models import RepeatCooldown
from app.schemas.tasks import EventTriggerInput, TaskCreateRequest
from app.services.analytics_service import capture
from app.services.canvas_markdown import starting_canvas
from app.services.tasks.engine.hearing import offer
from app.services.tasks.making import make_task
from app.utils.timezone import Timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskAppLearnerProvisioned
from shared.py.ids import new_object_id
from shared.py.wide_events import log

APP_LEARNER_REF = ExternalRef(source=ExternalRefSource.APP_LEARNER, id=APP_LEARNER_REF_ID)


async def provision_app_learner(user_id: str, connected: IntegrationConnectedPayload) -> None:
    """Make sure a paying user has a learner that hears this connect; never revive one they stopped."""
    log.set_ns("app_learner", operation="provision", user_id=user_id)
    if not await is_paid(user_id):
        log.set_ns("app_learner", outcome="skipped_unpaid")
        return
    if await task_repository.latest_about(user_id, APP_LEARNER_REF) is None:
        await _open_learner(user_id)
    learner = await task_repository.latest_about(user_id, APP_LEARNER_REF)
    if learner is None or learner.completed_at is not None:
        log.set_ns("app_learner", outcome="stopped_by_user")
        return
    event = AppEvent(
        trigger_name=INTEGRATION_CONNECTED_TRIGGER,
        payload=connected.model_dump(),
        # Never the payload's: a return after the hold is news again.
        key=new_object_id(),
        user_id=user_id,
    )
    triggers = (await task_trigger_repository.for_tasks(user_id, [learner.id])).get(learner.id, [])
    heard = [
        await offer(trigger, event, datetime.now(UTC))
        for trigger in triggers
        if trigger.trigger_name == INTEGRATION_CONNECTED_TRIGGER
    ]
    log.set_ns("app_learner", outcome="listening", task_id=learner.id, fired=any(heard))


async def _open_learner(user_id: str) -> None:
    """Make the learner; two provisionings at once make one."""
    request = TaskCreateRequest(
        title=APP_LEARNER_TITLE,
        body=APP_LEARNER_DESCRIPTION,
        assignee=TaskAssignee.GAIA,
        delivery=TaskDelivery.BRIEF,
        reads_only_from_apps=True,
        triggers=[
            EventTriggerInput(
                trigger_name=INTEGRATION_CONNECTED_TRIGGER,
                repeat_cooldown=RepeatCooldown(
                    key_fields=list(APP_LEARNER_ACCOUNT_FIELDS),
                    seconds=int(APP_LEARNER_REPEAT_COOLDOWN.total_seconds()),
                ),
            )
        ],
    )
    extras = TaskExtras(
        origin=TaskOrigin.SYSTEM,
        external_ref=APP_LEARNER_REF,
        notes={TaskDocumentKind.CANVAS: starting_canvas(APP_LEARNER_TITLE)},
    )
    try:
        # pragma: no mutate start — it starts at no clock time
        await make_task(user_id, request, Timezone.utc().value, extras)
        # pragma: no mutate end
    except AlreadyExistsError:
        log.set_ns("app_learner", outcome="opened_by_another")
        return
    capture(UserId(user_id), TaskAppLearnerProvisioned())
