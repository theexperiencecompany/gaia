"""The Sunday look at tasks nobody touches: ask whether they are still wanted, and close those nobody kept.

One that something will start, that is due later or that waits its turn is never looked at. What is
closed can be reopened like anything finished.
"""

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Final

from app.constants.notifications import TASKS_PATH, LinkPurpose, NotificationKind
from app.constants.task_work import TaskCompleter
from app.constants.tasks import TIDY_DAY, TIDY_HOUR, TIDY_KEPT_FOR, TIDY_NAMED
from app.constants.user_activity import ActivityStatus
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.notification.details_models import TasksTidiedNotification
from app.models.notification.notification_models import NotificationSourceEnum, notification_id
from app.models.outbox_models import Owed, TellOwed
from app.models.task_models import TaskDocument, TaskUpdate
from app.models.tell_models import TasksTidied, Tell, TellLink
from app.services.tasks.engine.closing import close
from app.services.tasks.keeping_up import count, state_changed
from app.services.tasks.state import closes_at
from app.services.user_activity.status import activity_status_of
from app.utils.timezone import Timezone
from shared.py.analytics.catalog.tasks import TaskTidyAnswered

_HALF_AN_HOUR: Final = 30


async def tidy_up(now: datetime) -> int:
    """Look at the untouched tasks of everyone whose Sunday morning it is; return how many heard of it."""
    told = 0
    for user_id, timezone in (await task_repository.owners_of_untouched(now)).items():
        here = now.astimezone(Timezone.parse_strict(timezone).tzinfo)
        if _is_time(here):
            told += await _tidy(user_id, here)
    return told


def _is_time(here: datetime) -> bool:
    """Whether it is the one look of the week: the clock comes by twice an hour, which is once in each half."""
    return here.weekday() == TIDY_DAY and here.hour == TIDY_HOUR and here.minute < _HALF_AN_HOUR


@unit_of_work
async def _tidy(user_id: str, now: datetime) -> bool:
    """Close what they were asked about a week ago, and ask about what has sat since; False when there is nothing to say.

    Someone who is away is not asked, so nothing of theirs is closed behind their back.
    """
    if await activity_status_of(user_id) is ActivityStatus.DORMANT:
        return False
    closed: list[TaskDocument] = []
    asked: list[TaskDocument] = []
    for task in await task_repository.untouched(user_id, now):
        closes = closes_at(task)
        if closes is None:
            await task_repository.update(
                task.id, user_id=user_id, update=TaskUpdate(tidy_asked_at=now)
            )
            asked.append(task)
        elif closes.astimezone(now.tzinfo).date() <= now.date():
            await close(task, TaskCompleter.SYSTEM, now)
            closed.append(task)
    if not closed and not asked:
        return False
    tell = _tell(user_id, asked, closed, now)
    await outbox_repository.add([Owed(payload=TellOwed(tell=tell), key=tell.id)], user_id=user_id)
    state_changed(user_id)
    return True


def _tell(
    user_id: str, asked: Sequence[TaskDocument], closed: Sequence[TaskDocument], now: datetime
) -> Tell:
    return Tell(
        id=notification_id(user_id, "tasks_tidied", f"{now:%Y-%m-%d}"),
        user_id=user_id,
        facts=(
            TasksTidied(
                asked=tuple(task.title for task in asked[:TIDY_NAMED]),
                asked_count=len(asked),
                closed=tuple(task.title for task in closed[:TIDY_NAMED]),
                closed_count=len(closed),
            ),
        ),
        links=(TellLink(purpose=LinkPurpose.OPEN_TASKS, url=TASKS_PATH),),
        source=NotificationSourceEnum.BACKGROUND_JOB,
        details=TasksTidiedNotification(kind=NotificationKind.TASKS_TIDIED),
    )


@unit_of_work
async def settle(user_id: str, task_ids: Collection[str], *, is_kept: bool, now: datetime) -> None:
    """Keep or close what GAIA asked about; one that was touched since then is left as it is."""
    settled = 0
    for task_id in sorted(set(task_ids)):
        task = await task_repository.lock(task_id, user_id=user_id)
        if task is None or closes_at(task) is None:
            continue
        settled += 1
        if is_kept:
            await task_repository.update(
                task_id,
                user_id=user_id,
                update=TaskUpdate(tidy_asked_at=None, kept_until=now + TIDY_KEPT_FOR),
            )
        else:
            await close(task, TaskCompleter.USER, now)
    if settled:
        count(user_id, TaskTidyAnswered(tasks=settled, is_kept=is_kept))
        state_changed(user_id)
