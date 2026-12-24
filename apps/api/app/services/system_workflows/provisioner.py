"""Making the tasks GAIA sets up for a user: the briefs, and what an app they connect comes with."""

from collections.abc import Sequence

from app.constants.notifications import TASKS_PATH, LinkPurpose, NotificationKind
from app.constants.tasks import TaskOrigin
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.tasks import task_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.decorators.entitlements import is_paid
from app.models.notification.details_models import SystemWorkflowsProvisionedNotification
from app.models.notification.notification_models import (
    NotificationSourceEnum,
    NotificationType,
    notification_id,
)
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskExtras
from app.models.tell_models import TasksSetUp, Tell, TellLink
from app.models.user_models import UserDocument
from app.schemas.tasks import ScheduleTriggerInput, TaskCreateRequest, TaskUpdateRequest
from app.services.briefing.schedule import resync_briefing_schedules
from app.services.conversation.tell_queue import tell_user
from app.services.system_workflows.behaviour import SystemTask
from app.services.system_workflows.definitions import SYSTEM_TASKS_BY_INTEGRATION
from app.services.system_workflows.definitions.briefing import BRIEFING_SYSTEM_TASKS
from app.services.system_workflows.recipes import install_recipe
from app.services.system_workflows.registry import behaviour_of
from app.services.tasks import writing
from app.services.tasks.errors import rule_broken
from app.services.tasks.making import make_task
from app.services.tasks.reading import require_task
from app.utils.timezone import Timezone
from shared.py.wide_events import log

#: Every task GAIA sets up, by key: what a reset puts back.
SYSTEM_TASKS: dict[str, SystemTask] = {
    task.key: task
    for tasks in (*SYSTEM_TASKS_BY_INTEGRATION.values(), BRIEFING_SYSTEM_TASKS)
    for task in tasks
}


async def provision_built_in_tasks(
    user_id: str, integration_id: str, integration_display_name: str, notify: bool = True
) -> None:
    """Make the tasks a newly connected app comes with; one the user already has is left alone.

    notify is False during onboarding, whose own screen shows them.
    """
    log.set_ns("system_tasks", integration_id=integration_id)
    made = await _provision(
        await _require_user(user_id), SYSTEM_TASKS_BY_INTEGRATION.get(integration_id, ())
    )
    if made and notify:
        await _say_what_was_set_up(user_id, integration_display_name, made)


async def provision_briefing_tasks(user_id: str) -> None:
    """Make the user's briefs, then fit them, new or not, to their schedule and plan."""
    user = await _require_user(user_id)
    await _provision(user, BRIEFING_SYSTEM_TASKS)
    await resync_briefing_schedules(user)


async def _provision(user: UserDocument, wanted: Sequence[SystemTask]) -> list[SystemTask]:
    """Make each task the user has never had; a failure raises, and trying again makes the rest.

    A free user's waits for Pro, switched off for the lapsed plan, which upgrading undoes.
    """
    had = {task.system_key for task in await task_repository.system_tasks(user.id)}
    timezone = _zone(user)
    made = []
    for definition in wanted:
        if definition.key in had:
            continue
        try:
            await _set_up(user, definition, timezone)
        except AlreadyExistsError:
            # Another provisioning made it first; that one carries on.
            continue
        made.append(definition)
    log.set_ns("system_tasks", made=[definition.key for definition in made])
    return made


@unit_of_work
async def _set_up(user: UserDocument, definition: SystemTask, timezone: str) -> None:
    """Make one task with its recipe, off when the user's plan does not run it: all of it or nothing."""
    extras = TaskExtras(origin=TaskOrigin.SYSTEM, system_key=definition.key)
    task = await make_task(user.id, await _fitted(definition, user), timezone, extras)
    await install_recipe(task)
    if not await is_paid(user.id):
        await writing.switch_off_for(user.id, task.id, DeactivationReason.SUBSCRIPTION_LAPSED)


async def _fitted(definition: SystemTask, user: UserDocument) -> TaskCreateRequest:
    """Return what to make for this user: a brief comes at the time their schedule gives it."""
    cron_for = behaviour_of(definition.key).cron_for
    if cron_for is None:
        return definition.request
    return definition.request.model_copy(
        update={"triggers": [ScheduleTriggerInput(cron=await cron_for(user))]}
    )


@unit_of_work
async def reset_to_default(user_id: str, task_id: str) -> None:
    """Put a task GAIA set up back as it was made; whether it is on, and its runs, stay."""
    task = await require_task(user_id, task_id)
    definition = SYSTEM_TASKS.get(task.system_key) if task.system_key is not None else None
    if definition is None:
        raise rule_broken("Only a task GAIA set up can be put back to how it was")
    user = await _require_user(user_id)
    request = await _fitted(definition, user)
    await writing.replace_all_triggers(user_id, task_id, request.triggers, _zone(user))
    as_made = TaskUpdateRequest(
        title=request.title,
        body=request.body,
        delivery=request.delivery,
        app_ids=request.app_ids,
    )
    # pragma: no mutate start — it names no time to read in a zone
    await writing.update_task(user_id, task_id, as_made, _zone(user))
    # pragma: no mutate end
    await install_recipe(await require_task(user_id, task_id))


async def _say_what_was_set_up(user_id: str, app: str, made: Sequence[SystemTask]) -> None:
    titles = [definition.request.title for definition in made]
    await tell_user(
        Tell(
            id=notification_id(
                user_id, "system_workflows_provisioned", app, ",".join(sorted(titles))
            ),
            user_id=user_id,
            facts=(TasksSetUp(integration=app, tasks=tuple(titles)),),
            links=(TellLink(purpose=LinkPurpose.OPEN_TASKS, url=TASKS_PATH),),
            source=NotificationSourceEnum.SYSTEM_WORKFLOWS_PROVISIONED,
            type=NotificationType.SUCCESS,
            priority=2,
            details=SystemWorkflowsProvisionedNotification(
                kind=NotificationKind.SYSTEM_WORKFLOWS_PROVISIONED, integration_display_name=app
            ),
        )
    )


async def _require_user(user_id: str) -> UserDocument:
    user = await user_repository.get(user_id)
    if user is None:
        raise LookupError(f"Cannot set up tasks for unknown user {user_id}")
    return user


def _zone(user: UserDocument) -> str:
    return user.timezone or Timezone.utc().value
