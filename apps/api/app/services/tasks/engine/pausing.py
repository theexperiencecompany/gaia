"""Switching a user's tasks off for a reason of GAIA's, and back on once that reason is gone."""

from datetime import datetime
from typing import Final

from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskDocument, TaskUpdate
from app.services.system_workflows.registry import behaviour_of
from app.services.tasks.clocks import restart_clocks
from app.services.tasks.listeners import let_go, listen_again

#: Switched off because an app it uses can't be reached.
FOR_AN_APP: Final = (
    DeactivationReason.INTEGRATION_EXPIRED,
    DeactivationReason.INTEGRATION_NEVER_CONNECTED,
)


@unit_of_work
async def pause_for(task: TaskDocument, reason: DeactivationReason, now: datetime) -> None:
    """Switch a live task off and say why; one the user already switched off stays theirs."""
    stored = await task_repository.lock(task.id, user_id=task.user_id)
    if stored is None or not stored.is_live:
        return
    await task_repository.update(
        task.id, user_id=task.user_id, update=TaskUpdate(paused_at=now, pause_reason=reason)
    )
    await stop(stored)


@unit_of_work
async def resume_one(paused: TaskDocument, timezone: str, now: datetime) -> None:
    """Switch a task GAIA switched off back on, with the events it kept; one the user took over stays."""
    stored = await task_repository.lock(paused.id, user_id=paused.user_id)
    if stored is None or stored.pause_reason is not paused.pause_reason:
        return
    await task_repository.update(
        paused.id, user_id=paused.user_id, update=TaskUpdate(paused_at=None, pause_reason=None)
    )
    await start_again(paused, timezone, now)


@unit_of_work
async def stop(task: TaskDocument, *, is_over: bool = False) -> None:
    """Take a task that is no longer live off the scheduler's list, its retry included.

    One that is over also lets its apps know; one only switched off may be back any moment.
    """
    await task_trigger_repository.stop_clocks(task.user_id, task.id)
    await task_run_repository.drop_retry(task.id)
    if on_switched_off := behaviour_of(task.system_key).on_switched_off:
        await on_switched_off(task.user_id)
    if is_over:
        listening = await task_trigger_repository.for_tasks(task.user_id, [task.id])
        await let_go(listening.get(task.id, []))


@unit_of_work
async def start_again(task: TaskDocument, timezone: str, now: datetime) -> None:
    """Put a task that is live again back on the scheduler's list, with the events it kept."""
    triggers = (await task_trigger_repository.for_tasks(task.user_id, [task.id])).get(task.id, [])
    await restart_clocks(triggers, timezone, now)
    await listen_again(triggers)
    await task_event_repository.ready_now(task.id, now)
    await task_trigger_repository.wake(await task_event_repository.waiting_triggers([task.id]), now)
