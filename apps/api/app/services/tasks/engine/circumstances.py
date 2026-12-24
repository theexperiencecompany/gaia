"""What happens around a user's tasks (a plan lapses, an app signs out, they come back) and what it does to them.

Each task moves in a transaction of its own, so one that breaks neither holds up the others nor
undoes them; what broke is raised once all have been tried, for the job to try again.
"""

from collections.abc import Awaitable, Iterable, Sequence
from datetime import UTC, datetime

from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.log_tags import LogTag
from app.constants.task_work import TaskCompleter
from app.constants.tasks import TriggerStatus
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskDocument, TaskTriggerUpdate
from app.services.system_workflows.registry import behaviour_of
from app.services.tasks.engine.closing import close_if_open
from app.services.tasks.engine.pausing import pause_for, resume_one
from app.services.tasks.listeners import let_go, listen_again, listen_through
from app.utils.timezone import Timezone
from shared.py.wide_events import log

_FOR_AN_APP = (
    DeactivationReason.INTEGRATION_EXPIRED,
    DeactivationReason.INTEGRATION_NEVER_CONNECTED,
)


async def plan_lapsed(user_id: str) -> int:
    """Switch off everything GAIA does for a user whose plan ended; return how many.

    Nothing stops while another subscription still pays. Their own reminders wait: each is
    switched off when it would next ring.
    """
    if await subscription_repository.get_active_for_user(user_id):
        log.info(f"{LogTag.WORKFLOW} Lapse ignored: still subscribed", user_id=user_id)
        return 0
    return await _switch_off(
        await task_repository.live_of_gaia(user_id), DeactivationReason.SUBSCRIPTION_LAPSED
    )


async def plan_restored(user_id: str) -> int:
    """Switch back on what a lapsed plan switched off; what the user switched off stays off."""
    return await _switch_on(user_id, DeactivationReason.SUBSCRIPTION_LAPSED)


async def user_returned(user_id: str) -> int:
    """Switch back on what was switched off while the user was away."""
    return await _switch_on(user_id, DeactivationReason.USER_DORMANT)


@unit_of_work
async def app_lost(
    user_id: str, integration_id: str, account_id: str, *, is_primary: bool, is_last: bool
) -> list[str]:
    """Stop what an app account's death halts; return the titles of the tasks switched off.

    A listener stops with the one account it listens to, or with the last when it listens to all.
    Tasks act as the primary account, so those that use the app stop with it.
    """
    for trigger in await task_trigger_repository.of_app(user_id, integration_id):
        is_deaf = trigger.account_id == account_id or (trigger.account_id is None and is_last)
        if trigger.status is TriggerStatus.ACTIVE and is_deaf:
            await task_trigger_repository.update(
                trigger.id, user_id=user_id, update=TaskTriggerUpdate(status=TriggerStatus.PAUSED)
            )
    if not is_primary:
        return []
    stopped = [
        task
        for task in await task_repository.using_app(user_id, integration_id)
        if task.is_live and behaviour_of(task.system_key).pausable
    ]
    now = datetime.now(UTC)
    for task in stopped:
        await pause_for(task, DeactivationReason.INTEGRATION_EXPIRED, now)
    return [task.title for task in stopped]


@unit_of_work
async def account_removed(user_id: str, integration_id: str, account_id: str) -> int:
    """End what listens to an account the user took away, and the threads followed in it; return how many."""
    ended = [
        trigger
        for trigger in await task_trigger_repository.of_app(user_id, integration_id)
        if trigger.account_id == account_id and trigger.status is not TriggerStatus.ENDED
    ]
    for trigger in ended:
        await _end(trigger.id, user_id)
    if integration_id == GMAIL_INTEGRATION_ID:
        now = datetime.now(UTC)
        for task in await task_repository.followed_threads(user_id):
            if task.external_ref_account == account_id:
                await close_if_open(task, TaskCompleter.SYSTEM, now)
    return len(ended)


@unit_of_work
async def app_connected(
    user_id: str, integration_id: str, account_id: str | None, *, is_primary_live: bool
) -> int:
    """Bring back what an app's death stopped, now that it is connected; return how many tasks.

    One that still misses another app stays off, for when that one comes.
    """
    for trigger in await task_trigger_repository.of_app(user_id, integration_id):
        if trigger.status is TriggerStatus.PAUSED and trigger.account_id in (None, account_id):
            await task_trigger_repository.update(
                trigger.id, user_id=user_id, update=TaskTriggerUpdate(status=TriggerStatus.ACTIVE)
            )
    if not is_primary_live:
        return 0
    live = {task.id for task in await task_repository.live_of_gaia(user_id)}
    listeners = await task_trigger_repository.of_app(user_id, integration_id)
    # A task made before the app was connected has not been able to ask it for events.
    await listen_again([trigger for trigger in listeners if trigger.task_id in live])
    waiting = [
        task for reason in _FOR_AN_APP for task in await task_repository.paused_for(user_id, reason)
    ]
    apps = await task_repository.apps(user_id, [task.id for task in waiting])
    ready = [
        task
        for task in waiting
        if all(
            app.is_connected or app.integration_id == integration_id
            for app in apps.get(task.id, [])
        )
    ]
    timezone, now = await _zone_of(user_id), datetime.now(UTC)
    for task in ready:
        await resume_one(task, timezone, now)
    return len(ready)


@unit_of_work
async def primary_changed(user_id: str, integration_id: str) -> None:
    """Have every listener on an app hear it through the account that is primary now."""
    await listen_through(await task_trigger_repository.of_app(user_id, integration_id))


async def _switch_off(tasks: Sequence[TaskDocument], reason: DeactivationReason) -> int:
    now = datetime.now(UTC)
    return await _each(
        pause_for(task, reason, now) for task in tasks if behaviour_of(task.system_key).pausable
    )


async def _switch_on(user_id: str, reason: DeactivationReason) -> int:
    paused = await task_repository.paused_for(user_id, reason)
    timezone, now = await _zone_of(user_id), datetime.now(UTC)
    return await _each(resume_one(task, timezone, now) for task in paused)


async def _each(moves: Iterable[Awaitable[None]]) -> int:
    """Make every move, then raise what broke; return how many were made."""
    moved = 0
    broken: list[Exception] = []
    for move in moves:
        try:
            await move
            moved += 1
        except Exception as error:  # the others must still move
            broken.append(error)
    log.set_ns("task_circumstances", moved=moved, broken=len(broken))
    if broken:
        raise ExceptionGroup(f"{len(broken)} tasks did not follow", broken)
    return moved


@unit_of_work
async def _end(trigger_id: str, user_id: str) -> None:
    # pragma: no mutate start — the listener was just read for this user
    trigger = await task_trigger_repository.get(trigger_id, user_id=user_id)
    # pragma: no mutate end
    if trigger is None:
        return
    await let_go([trigger])
    await task_trigger_repository.update(
        trigger_id, user_id=user_id, update=TaskTriggerUpdate(status=TriggerStatus.ENDED)
    )


async def _zone_of(user_id: str) -> str:
    user = await user_repository.get(user_id)
    return (user.timezone if user is not None else None) or Timezone.utc().value
