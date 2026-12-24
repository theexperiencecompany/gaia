"""Checking the watches that are due: read with no transaction open, then settle it all in one."""

import asyncio
from datetime import datetime, timedelta

from app.constants.tasks import (
    CODE_RUNGS,
    WATCH_BATCH,
    WATCH_BLIND_LIMIT,
    WATCH_SECOND_READ,
    WATCHES_AT_ONCE,
    TriggerStatus,
    WatchTemplate,
)
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_models import (
    TaskEventDocument,
    TaskTriggerDocument,
    TaskTriggerUpdate,
    TaskWatch,
    WatchNote,
)
from app.services.tasks.watching.judging import Verdict, judge
from app.services.tasks.watching.sources import Reading, Unseen, read
from shared.py.ids import new_object_id
from shared.py.wide_events import log


async def check_due(now: datetime) -> int:
    """Check every watch whose time has come, a few at a time; return how many had something to tell."""
    due = await task_trigger_repository.due_watches(now, limit=WATCH_BATCH)
    gate = asyncio.Semaphore(WATCHES_AT_ONCE)

    async def _one(trigger: TaskTriggerDocument) -> bool:
        async with gate:
            try:
                return await _check(trigger, now)
            except Exception as error:
                # One that breaks is checked again at its next time, without holding up the rest.
                log.error(
                    "tasks.watch_check_failed",
                    trigger_id=trigger.id,
                    error=str(error),
                    error_type=type(error).__name__,
                )
                return False

    return sum(await asyncio.gather(*(_one(trigger) for trigger in due)))


async def _check(trigger: TaskTriggerDocument, now: datetime) -> bool:
    watch = trigger.watch
    if watch is None:
        raise ValueError(f"watch {trigger.id} has nothing to read")
    if watch.source.rung not in CODE_RUNGS or watch.template in _GAIA_LOOKS:
        return await _have_gaia_look(trigger, watch, now)
    if not await _claim(trigger, watch, now):
        return False
    return await _settle(trigger, await read(watch), now)


async def _claim(trigger: TaskTriggerDocument, watch: TaskWatch, now: datetime) -> bool:
    """Take this look, and set the time of the next; False when another worker has it."""
    return await task_trigger_repository.claim_check(
        trigger, now + timedelta(minutes=watch.every_minutes)
    )


#: What no reading can answer: whether someone wrote back, or something with no one place to look.
_GAIA_LOOKS = frozenset({WatchTemplate.REPLY_BY, WatchTemplate.OPEN})


@unit_of_work
async def _have_gaia_look(trigger: TaskTriggerDocument, watch: TaskWatch, now: datetime) -> bool:
    """Start a run that looks for itself; a deadline is looked at once."""
    # The task before its trigger, as every edit of a task takes them: the other way round, a look
    # and the user switching the task off would each wait for the other.
    stored = await _lock(trigger)
    if stored is None or not await _claim(trigger, watch, now):
        return False
    await _tell(stored, {"look_for": watch.sentence}, f"look:{now.isoformat()}", now)
    if watch.template is WatchTemplate.REPLY_BY:
        await _count(stored, is_final=True)
    # Looking is not finding: any other watch goes on until the run that finds it completes the task.
    return True


@unit_of_work
async def _settle(trigger: TaskTriggerDocument, reading: Reading, now: datetime) -> bool:
    """Remember a reading and hand on what it means, both or neither."""
    stored = await _lock(trigger)
    if stored is None or stored.watch is None:
        return False
    watch = stored.watch
    if isinstance(reading, Unseen):
        return await _out_of_sight(stored, watch, reading, now)
    verdict = judge(watch, reading, await task_trigger_repository.known_items(stored.id))
    await _remember(stored, verdict, reading.value, now)
    if verdict.told is None:
        return False
    payload: dict[str, object] = {"watch": watch.sentence, "change": verdict.told}
    if verdict.items:
        payload["items"] = [{"title": item.title, "url": item.url} for item in verdict.items]
    await _tell(stored, payload, f"change:{now.isoformat()}", now)
    await _count(stored, is_final=verdict.is_final)
    return True


async def _lock(trigger: TaskTriggerDocument) -> TaskTriggerDocument | None:
    """Return the watch as it stands, its task held; None once it is off, over or gone."""
    task = await task_repository.lock(trigger.task_id, user_id=trigger.user_id)
    # pragma: no mutate start — the id is this watch's own, so its owner only says so again
    stored = await task_trigger_repository.get(trigger.id, user_id=trigger.user_id)
    # pragma: no mutate end
    if task is None or not task.is_live or stored is None:
        return None
    return stored if stored.status is TriggerStatus.ACTIVE else None


@unit_of_work
async def _remember(
    trigger: TaskTriggerDocument,
    verdict: Verdict,
    value: str | None,
    now: datetime,
) -> None:
    """Keep what was seen; a change to be read again keeps the old value until it is sure."""
    noted = WatchNote(last_checked_at=now, blind_reason=None, blind_since=None)
    if verdict.needs_second_read:
        noted = noted.model_copy(update={"unconfirmed_value": value, "unconfirmed_since": now})
        await task_trigger_repository.update(
            trigger.id,
            user_id=trigger.user_id,
            update=TaskTriggerUpdate(next_fire_at=now + WATCH_SECOND_READ),
        )
    else:
        noted = noted.model_copy(update={"unconfirmed_value": None, "unconfirmed_since": None})
        if value is not None:
            noted = noted.model_copy(update={"last_value": value})
    await task_trigger_repository.note_check(trigger.id, noted)
    await task_trigger_repository.remember_items(trigger.id, verdict.keys)


@unit_of_work
async def _out_of_sight(
    trigger: TaskTriggerDocument, watch: TaskWatch, unseen: Unseen, now: datetime
) -> bool:
    """Note that a source can't be read; after days of it, stop and have GAIA find another way."""
    since = watch.blind_since or now
    await task_trigger_repository.note_check(
        trigger.id,
        WatchNote(blind_reason=unseen.reason, blind_since=since),
    )
    if now - since < WATCH_BLIND_LIMIT:
        return False
    await task_trigger_repository.update(
        trigger.id,
        user_id=trigger.user_id,
        update=TaskTriggerUpdate(status=TriggerStatus.PAUSED, next_fire_at=None),
    )
    await _tell(
        trigger,
        {
            "watch": watch.sentence,
            "cannot_read": watch.source.url,
            "why": unseen.reason.value,
            "since": since.isoformat(),
        },
        f"blind:{since.isoformat()}",
        now,
    )
    return True


async def _tell(
    trigger: TaskTriggerDocument, payload: dict[str, object], key: str, now: datetime
) -> None:
    """Keep what a watch has to say for a run of its own."""
    await task_event_repository.receive(
        TaskEventDocument(
            id=new_object_id(),
            user_id=trigger.user_id,
            trigger_id=trigger.id,
            task_id=trigger.task_id,
            event_key=key,
            payload=payload,
            received_at=now,
            ready_at=now,
        )
    )


async def _count(trigger: TaskTriggerDocument, *, is_final: bool) -> None:
    """Count one thing told, and end the watch once that was the last."""
    fires = trigger.fire_count + 1
    is_spent = is_final or (trigger.max_fires is not None and fires >= trigger.max_fires)
    changes = TaskTriggerUpdate(fire_count=fires)
    if is_spent:
        changes = TaskTriggerUpdate(fire_count=fires, status=TriggerStatus.ENDED, next_fire_at=None)
    await task_trigger_repository.update(trigger.id, user_id=trigger.user_id, update=changes)
