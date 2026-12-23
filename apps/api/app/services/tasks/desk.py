"""The Inbox desk: one task per user that goes through their mail each morning, ahead of the brief.

Its contract rides on every run (INBOX_DESK_RUN_GUIDANCE), its canvas and observations are its
memory, and what it finds is its run's report. Nothing here reads mail.
"""

from app.agents.prompts.inbox_desk_prompts import (
    INBOX_DESK_DELIVERY_RULE,
    INBOX_DESK_DESCRIPTION,
    INBOX_DESK_OBSERVATIONS_FILE,
)
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.task_work import INBOX_DESK_TITLE, PROVISION_INBOX_DESK_TASK
from app.constants.tasks import (
    TaskAssignee,
    TaskDelivery,
    TaskDocumentKind,
    TaskOrigin,
    TriggerKind,
)
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.users import user_repository
from app.decorators.entitlements import is_paid
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.task_models import TaskExtras
from app.models.user_models import UserDocument
from app.schemas.tasks import ScheduleTriggerInput, TaskCreateRequest
from app.services.analytics_service import capture
from app.services.briefing.run_times import inbox_desk_recurrence
from app.services.canvas_markdown import starting_canvas
from app.services.integrations.user_integrations import get_connected_integration_ids
from app.services.tasks import writing
from app.utils.redis_utils import RedisPoolManager
from app.utils.timezone import Timezone
from app.workers.queue import enqueue_worker_job
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskInboxDeskProvisioned
from shared.py.wide_events import log

INBOX_DESK_REF = ExternalRef(source=ExternalRefSource.INBOX_DESK, id=GMAIL_INTEGRATION_ID)


async def provision_inbox_desk(user_id: str) -> None:
    """Make sure a paying user with Gmail has an Inbox desk; never revive one they stopped.

    Safe to repeat on every Gmail connect or plan start.
    """
    log.set_ns("inbox_desk", operation="provision", user_id=user_id)
    if not await is_paid(user_id):
        log.set_ns("inbox_desk", outcome="skipped_unpaid")
        return
    if GMAIL_INTEGRATION_ID not in await get_connected_integration_ids(user_id):
        log.set_ns("inbox_desk", outcome="skipped_no_gmail")
        return
    user = await user_repository.get(user_id)
    if user is None:
        raise LookupError(f"Cannot open an Inbox desk for unknown user {user_id}")
    existing = await task_repository.latest_about(user_id, INBOX_DESK_REF)
    if existing is None:
        await _open_desk(user)
        return
    if existing.completed_at is not None:
        log.set_ns("inbox_desk", outcome="stopped_by_user", task_id=existing.id)
        return
    triggers = (await task_trigger_repository.for_tasks(user_id, [existing.id])).get(
        existing.id, []
    )
    if not any(trigger.kind is TriggerKind.SCHEDULE for trigger in triggers):
        await writing.add_trigger(user_id, existing.id, await _each_morning(user), _zone(user))
    log.set_ns("inbox_desk", outcome="armed", task_id=existing.id)


async def queue_inbox_desk_provision(user_id: str) -> None:
    """Hand provision_inbox_desk to the worker, which tries again until the desk is there."""
    pool = await RedisPoolManager.get_pool()
    await enqueue_worker_job(pool, PROVISION_INBOX_DESK_TASK, user_id)


async def follow_the_brief(user_id: str, before: str, after: str) -> None:
    """Move an open desk that runs on before, the old brief hour's cron, onto after.

    A desk the user gave a time of its own stays where they put it.
    """
    if before == after:
        return
    desk = await task_repository.latest_about(user_id, INBOX_DESK_REF)
    if desk is None or desk.completed_at is not None:
        return
    user = await user_repository.get(user_id)
    if user is None:
        raise LookupError(f"Inbox desk {desk.id} belongs to no user {user_id}")
    triggers = (await task_trigger_repository.for_tasks(user_id, [desk.id])).get(desk.id, [])
    for trigger in triggers:
        if trigger.cron == before:
            await writing.replace_trigger(
                user_id, desk.id, trigger.id, ScheduleTriggerInput(cron=after), _zone(user)
            )
            log.info("inbox_desk.followed_the_brief", task_id=desk.id, cron=after)


async def _open_desk(user: UserDocument) -> None:
    """Open the desk; two provisionings at once open one."""
    request = TaskCreateRequest(
        title=INBOX_DESK_TITLE,
        body=INBOX_DESK_DESCRIPTION,
        assignee=TaskAssignee.GAIA,
        triggers=[await _each_morning(user)],
        app_ids=[GMAIL_INTEGRATION_ID],
        delivery=TaskDelivery.BRIEF,
    )
    extras = TaskExtras(
        origin=TaskOrigin.SYSTEM,
        external_ref=INBOX_DESK_REF,
        notes={
            TaskDocumentKind.CANVAS: starting_canvas(INBOX_DESK_TITLE, [INBOX_DESK_DELIVERY_RULE]),
            TaskDocumentKind.OBSERVATIONS: INBOX_DESK_OBSERVATIONS_FILE,
        },
    )
    try:
        desk = await writing.create_task(user.id, request, _zone(user), extras=extras)
    except AlreadyExistsError:
        log.set_ns("inbox_desk", outcome="opened_by_another")
        return
    capture(UserId(user.id), TaskInboxDeskProvisioned())
    log.set_ns("inbox_desk", outcome="opened", task_id=desk.id)


async def _each_morning(user: UserDocument) -> ScheduleTriggerInput:
    """Return the desk's daily time, ahead of the user's brief."""
    schedule = (await briefing_state_repository.state_for(user.id)).schedule
    return ScheduleTriggerInput(cron=inbox_desk_recurrence(schedule, user.effective_quiet_hours))


def _zone(user: UserDocument) -> str:
    return user.timezone or Timezone.utc().value
