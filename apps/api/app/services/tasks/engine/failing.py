"""A run that did not work: why, in the user's words, and telling them once for a run of failures."""

from http import HTTPStatus
from typing import Final

from pydantic import BaseModel

from app.config.oauth_config import get_integration_by_toolkit
from app.constants.notifications import TASKS_PATH, LinkPurpose, NotificationKind
from app.constants.tasks import CUT_OFF, DIDNT_ANSWER, SIGNED_OUT, TOOK_TOO_LONG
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
from app.services.tasks.errors import BrokeOffError
from app.utils.errors import AppError, IntegrationNotConnectedError

#: Why a run ended early, where how it ended says it all.
_ENDED_EARLY: Final = {RunEndReason.TIMED_OUT: TOOK_TOO_LONG, RunEndReason.INTERRUPTED: CUT_OFF}


class _FailedCall(BaseModel):
    """What the error of a call to an app says of that call."""

    toolkit: str | None = None


def why_it_broke(reason: RunEndReason, error: BaseException | None = None) -> str | None:
    """Return why a run broke off as its user reads it; None when all that is known is technical."""
    if isinstance(error, BrokeOffError):
        return error.why
    if isinstance(error, IntegrationNotConnectedError):
        name = error.integration_name
        return SIGNED_OUT.format(app=name) if name is not None else None
    if isinstance(error, AppError):
        return _went_silent(error)
    return _ENDED_EARLY.get(reason)


def _went_silent(error: AppError) -> str | None:
    """Say which app a call to it got no answer from; None for any other error."""
    toolkit = _FailedCall.model_validate({**error.meta, **error.public}).toolkit
    if error.status_code < HTTPStatus.INTERNAL_SERVER_ERROR or toolkit is None:
        return None
    app = get_integration_by_toolkit(toolkit)
    return DIDNT_ANSWER.format(app=app.name) if app is not None else None


async def owe_the_bad_news(
    task: TaskDocument, run: TaskRunDocument, result: RunResult, *, runs_again: bool
) -> None:
    """Owe the user one message when a run failed for good; the caller holds the task's lock."""
    if (
        result.status != "failed"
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
                why=result.summary,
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
    ran = await task_run_repository.that_ran(task.user_id, task.id, limit=tries + 1)
    return len(ran) > tries and ran[tries].status == "failed"
