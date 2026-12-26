"""Making a task or a trigger that listens to an app: the app is asked first, then it is stored."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Final

from app.constants.tasks import TriggerSetter
from app.models.task_models import TaskDocument, TaskExtras, TaskTriggerDocument
from app.schemas.tasks import AtTriggerInput, TaskCreateRequest, TriggerInput
from app.services.tasks import writing
from app.services.tasks.listeners import forget, listen_for

#: When the scheduler starts what is to start now, should the one who asked for it not get to it.
_STARTS_WITHIN: Final = timedelta(minutes=1)


async def make_task(
    user_id: str,
    request: TaskCreateRequest,
    timezone: str,
    extras: TaskExtras = TaskExtras(),
    waits_for: Sequence[TriggerInput] = (),
) -> TaskDocument:
    """Make a task; an app that will not send its events refuses the whole of it.

    waits_for is what GAIA itself listens for to go on with the task.
    """
    if request.starts_now and not request.triggers:
        # Once, now: with no start of its own it would wait to be asked again, and never be finished.
        at = AtTriggerInput(run_at=datetime.now(UTC) + _STARTS_WITHIN)
        request = request.model_copy(update={"triggers": [at]})
    triggers = [*request.triggers, *waits_for]
    agreed = await listen_for(user_id, "a new task", triggers)
    try:
        return await writing.create_task(user_id, request, timezone, agreed, extras, waits_for)
    except Exception:
        await forget(user_id, triggers, agreed)
        raise


async def add_trigger(
    user_id: str,
    task_id: str,
    trigger: TriggerInput,
    timezone: str,
    set_by: TriggerSetter = TriggerSetter.USER,
) -> TaskTriggerDocument:
    """Give a task one more thing that starts it."""
    agreed = await listen_for(user_id, task_id, [trigger])
    try:
        return await writing.add_trigger(user_id, task_id, trigger, timezone, agreed.get(0), set_by)
    except Exception:
        await forget(user_id, [trigger], agreed)
        raise


async def replace_trigger(
    user_id: str, task_id: str, trigger_id: str, trigger: TriggerInput, timezone: str
) -> None:
    """Change when a task starts, or what it listens for."""
    agreed = await listen_for(user_id, task_id, [trigger])
    try:
        await writing.replace_trigger(
            user_id, task_id, trigger_id, trigger, timezone, agreed.get(0)
        )
    except Exception:
        await forget(user_id, [trigger], agreed)
        raise
