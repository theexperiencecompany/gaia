"""Telling the user a task could not be done, once for a run of failures and not once for each."""

from app.constants.notifications import TASKS_PATH, LinkPurpose, NotificationKind
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.models.notification.details_models import TaskNotification
from app.models.notification.notification_models import (
    NotificationSourceEnum,
    NotificationType,
    notification_id,
)
from app.models.outbox_models import Owed, TellOwed
from app.models.task_models import RunResult, TaskDocument, TaskRunDocument
from app.models.tell_models import RunAfter, RunNotDone, Tell, TellLink
from app.models.workflow_execution_models import RunEndReason
from app.services.system_workflows.registry import behaviour_of

_LOOK_BACK = 20


async def owe_the_bad_news(
    task: TaskDocument, run: TaskRunDocument, result: RunResult, *, runs_again: bool
) -> None:
    """Owe the user one message when a run failed for good; the caller holds the task's lock."""
    if (
        result.status != "failed"
        or result.end_reason is RunEndReason.STOPPED
        or not task.is_live
        or not behaviour_of(task.system_key).notify_on_failure
        or await task_event_repository.is_anything_waiting(task.id)
    ):
        return
    tries = await _tries(run)
    if await _already_told(task, tries):
        return
    tell = Tell(
        id=notification_id(task.user_id, "task_failed", run.id),
        user_id=task.user_id,
        facts=(
            RunNotDone(
                title=task.title,
                after=RunAfter.NEXT_OCCURRENCE if runs_again else RunAfter.STOPPED,
                attempts=tries,
            ),
        ),
        links=(TellLink(purpose=LinkPurpose.OPEN_TASK, url=f"{TASKS_PATH}/{task.id}"),),
        source=NotificationSourceEnum.BACKGROUND_JOB,
        type=NotificationType.ERROR,
        details=TaskNotification(kind=NotificationKind.TASK, task_id=task.id),
    )
    await outbox_repository.add(
        [Owed(payload=TellOwed(tell=tell), key=tell.id)], user_id=task.user_id
    )


async def _tries(run: TaskRunDocument) -> int:
    """Return how many runs in a row tried this: its own attempts, or those its events went through."""
    events = await task_event_repository.of_run(run.id)
    return max([run.attempt, *(event.tries for event in events)])


async def _already_told(task: TaskDocument, tries: int) -> bool:
    """Whether the run before these tries failed too: an hourly task that is broken says so once."""
    recent = await task_run_repository.page(task.user_id, task.id, limit=_LOOK_BACK)
    ran = [past for past in recent if past.status in ("success", "failed")]
    before = ran[tries : tries + 1]
    return bool(before) and before[0].status == "failed"
