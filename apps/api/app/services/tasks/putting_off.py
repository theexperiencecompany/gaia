"""Leaving what a task asks for later: it is out of sight until the time the user chose, then GAIA asks again."""

from datetime import datetime

from app.constants.notifications import (
    NotificationKind,
    ProactiveMessageClass,
)
from app.constants.tasks import LATER_AT_MOST, TASK_START_BATCH
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.put_off_asks import put_off_ask_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.notification.details_models import TaskNotification
from app.models.notification.notification_models import (
    NotificationSourceEnum,
    notification_id,
)
from app.models.outbox_models import Owed, TellOwed
from app.models.task_ask_models import LinkAnswer, PutOffAsk
from app.models.tell_models import AskedAgain, Tell
from app.services.tasks.answered import keep_last_answer
from app.services.tasks.ask_link import ask_link
from app.services.tasks.ask_ways import morning_after
from app.services.tasks.asks import digest_of
from app.services.tasks.engine.channels import named_channels
from app.services.tasks.engine.one_by_one import one_by_one
from app.services.tasks.errors import nothing_asked, rule_broken
from app.services.tasks.keeping_up import count, state_changed
from app.services.tasks.reading import ask_of
from app.utils.timezone import Timezone
from shared.py.analytics.catalog.tasks import TaskAskPutOff


@unit_of_work
async def put_off(
    user_id: str, task_id: str, at: datetime | None, timezone: str, now: datetime
) -> None:
    """Leave what a task asks until at, tomorrow morning when they named no time; raise when it cannot wait."""
    ask = await ask_of(user_id, task_id)
    if ask is None or not ask.ways.later:
        raise nothing_asked()
    until = at or morning_after(now.astimezone(Timezone.parse_strict(timezone).tzinfo))
    if not now < until <= now + LATER_AT_MOST:
        raise rule_broken("Choose a time that is still ahead, within a year")
    await put_off_ask_repository.put_off(
        PutOffAsk(user_id=user_id, task_id=task_id, asked=digest_of(ask), until=until)
    )
    count(user_id, TaskAskPutOff(hours=round((until - now).total_seconds() / 3600)))
    await keep_last_answer(user_id, task_id, LinkAnswer.LATER, [task_id])
    state_changed(user_id)


async def bring_back(now: datetime) -> int:
    """Ask again what users put off until now; return how many."""
    due = await put_off_ask_repository.due(now, limit=TASK_START_BATCH)
    return await one_by_one(due, _ask_again, now)


@unit_of_work
async def _ask_again(put_off: PutOffAsk, now: datetime) -> bool:
    """End what was put off and owe the user its message, unless they answered or it changed meanwhile."""
    del now
    task = await task_repository.lock(put_off.task_id, user_id=put_off.user_id)
    if task is None or not await put_off_ask_repository.is_over(put_off):
        return False
    state_changed(task.user_id)
    ask = await ask_of(task.user_id, task.id)
    if ask is None or digest_of(ask) != put_off.asked:
        return False
    tell = Tell(
        id=notification_id(
            task.user_id, "task_asks_again", f"{task.id}:{put_off.until.isoformat()}"
        ),
        user_id=task.user_id,
        facts=(
            AskedAgain(
                task=task.title, asks=" ".join(each for each in (ask.happened, ask.prompt) if each)
            ),
        ),
        links=(ask_link(task.user_id),),
        asks_for_task=task.id,
        source=NotificationSourceEnum.BACKGROUND_JOB,
        channels=tuple(named_channels(task.delivery_channel)),
        details=TaskNotification(kind=NotificationKind.TASK, task_id=task.id),
        # The user chose this time: quiet hours do not hold it.
        message_class=ProactiveMessageClass.USER_TIMED,
    )
    await outbox_repository.add(
        [Owed(payload=TellOwed(tell=tell), key=tell.id)], user_id=task.user_id
    )
    return True
