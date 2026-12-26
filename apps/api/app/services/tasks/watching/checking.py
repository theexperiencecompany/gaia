"""Checking the watches that are due: read with no transaction open, then settle it all in one.

Every check ends in one of two ways. It was surely looking at the right thing, and then the time
by which it has to be again moves on. Or it could not tell, and that time stands still: when it
passes, telling.tell_the_blind lets the user know, whatever kept the watch from being proven.
"""

import asyncio
from dataclasses import dataclass
from datetime import datetime
import time

from app.constants.tasks import (
    WATCH_BATCH,
    WATCH_LEASE,
    WATCH_LOSSES_COUNT_FOR,
    WATCH_ROUND_SECONDS,
    WATCHES_AT_ONCE,
    BlindReason,
    TriggerStatus,
    WatchTemplate,
)
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_models import (
    TaskDocument,
    TaskTriggerDocument,
    TaskTriggerUpdate,
    TaskWatch,
    WatchNote,
    WatchSource,
)
from app.services.scheduler_metrics import (
    ScheduledTaskKind,
    ScheduledTaskOutcome,
    observe_lateness,
    observe_outcome,
)
from app.services.tasks.watching.beginning import is_read_by_code, slowest_allowed
from app.services.tasks.watching.fetching import Fetches
from app.services.tasks.watching.looked import Look, Proven, Unproven, Watched
from app.services.tasks.watching.seen import Seen
from app.services.tasks.watching.telling import (
    have_gaia_look,
    note_moved,
    tell_back,
    tell_finding,
    tell_never,
)
from app.services.tasks.watching.timing import DOWN, next_look, next_try, prove_by
from app.services.tasks.watching.visiting import visit
from shared.py.wide_events import log


async def check_due(now: datetime) -> int:
    """Check every watch whose time has come, a few at a time; return how many had something to tell.

    A round goes on until none is due or its minute is up, so a crowd at one moment does not wait
    for later rounds.
    """
    started, told, checked = time.monotonic(), 0, 0
    while time.monotonic() - started < WATCH_ROUND_SECONDS:
        due = await task_trigger_repository.due_watches(now, limit=WATCH_BATCH)
        if not due:
            break
        fetches = Fetches()
        gate = asyncio.Semaphore(WATCHES_AT_ONCE)
        results = await asyncio.gather(*(_guarded(gate, each, fetches, now) for each in due))
        told += sum(results)
        checked += len(due)
    log.set_ns("task_watches", checked=checked, told=told)
    return told


async def _guarded(
    gate: asyncio.Semaphore, trigger: TaskTriggerDocument, fetches: Fetches, now: datetime
) -> bool:
    """Check one watch; one that breaks counts as not seen, so its user hears of it in time."""
    async with gate:
        if not await _claim(trigger, now):
            return False
        try:
            has_told = await _check(trigger, fetches, now)
        except Exception as error:
            log.error(
                "tasks.watch_check_failed",
                trigger_id=trigger.id,
                error=str(error),
                error_type=type(error).__name__,
                exc_info=True,
            )
            observe_outcome(ScheduledTaskKind.MONITOR, ScheduledTaskOutcome.FAILED)
            await _note_failure(trigger, now)
            return False
        observe_outcome(ScheduledTaskKind.MONITOR, ScheduledTaskOutcome.OK)
        return has_told


async def _claim(trigger: TaskTriggerDocument, now: datetime) -> bool:
    """Take this check for a few minutes: when this worker dies, another makes it then."""
    if not await task_trigger_repository.claim_check(trigger, now + WATCH_LEASE):
        return False
    if trigger.next_fire_at is not None:
        observe_lateness(ScheduledTaskKind.MONITOR, trigger.next_fire_at, now)
    return True


async def _check(trigger: TaskTriggerDocument, fetches: Fetches, now: datetime) -> bool:
    watch = trigger.watch
    if watch is None:
        raise ValueError(f"watch {trigger.id} has nothing to read")
    if not is_read_by_code(watch):
        return await _send_gaia(trigger, now)
    kept = await task_trigger_repository.kept_of(trigger.id)
    seen = Seen.unpack(kept.seen)
    looked, source = await visit(Watched(trigger.user_id, watch, kept.memory, seen), fetches, now)
    return await _settle(trigger, _Looked(looked, source, seen), now)


@dataclass(frozen=True, slots=True)
class _Looked:
    """A look, the source it was at last made on, and what the watch had seen before it."""

    look: Look
    source: WatchSource
    seen_before: Seen


@unit_of_work
async def _send_gaia(trigger: TaskTriggerDocument, now: datetime) -> bool:
    """Start a run that looks for itself; a deadline is looked at once."""
    held = await _lock(trigger, now)
    if held is None or held[1].watch is None:
        return False
    task, stored, watch = held[0], held[1], held[1].watch
    await _again_at(stored, next_look(watch, now))
    await have_gaia_look(task, stored, watch, now)
    return True


@unit_of_work
async def _settle(trigger: TaskTriggerDocument, made: _Looked, now: datetime) -> bool:
    """Remember a look and hand on what it means, all of it or none."""
    held = await _lock(trigger, now)
    if held is None or held[1].watch is None:
        return False
    task, stored, watch, looked = held[0], held[1], held[1].watch, made.look
    if isinstance(looked, Unproven):
        await _lost(stored, watch, looked, now)
        return False
    every = watch.every_minutes // 2 if looked.is_outrun else watch.every_minutes
    changes = {
        "source": made.source,
        "every_minutes": max(every, slowest_allowed(watch.template, made.source)),
    }
    is_new = looked.seen != made.seen_before
    await _proven(stored, watch.model_copy(update=changes), looked, now, has_new=is_new)
    if made.source.url != watch.source.url:
        await note_moved(task, stored, watch.source, made.source, now)
    return await _hand_on(task, stored, watch, looked, now)


async def _hand_on(
    task: TaskDocument,
    trigger: TaskTriggerDocument,
    watch: TaskWatch,
    looked: Proven,
    now: datetime,
) -> bool:
    """Tell what a proven look found, that it did not happen in time, or that GAIA can see again."""
    by = watch.condition.reply_by
    if looked.finding is not None:
        await tell_finding(task, trigger, watch, looked.finding, now, is_wanted=by is None)
        return True
    if by is not None and now >= by:
        await tell_never(task, trigger, watch, by, now)
        return True
    if watch.blind_told_at is not None:
        await tell_back(task, trigger, watch, looked.value, now)
        return True
    return False


async def _lock(
    trigger: TaskTriggerDocument, now: datetime
) -> tuple[TaskDocument, TaskTriggerDocument] | None:
    """Return the watch and its task as they stand, the task held.

    None once either is off, over or gone, and when this check took so long that another worker
    made it, or the user changed the watch meanwhile.
    """
    task = await task_repository.lock(trigger.task_id, user_id=trigger.user_id)
    stored = await task_trigger_repository.get(trigger.id, user_id=trigger.user_id)
    if task is None or not task.is_live or stored is None:
        return None
    is_ours = stored.next_fire_at == now + WATCH_LEASE
    return (task, stored) if stored.status is TriggerStatus.ACTIVE and is_ours else None


@unit_of_work
async def _proven(
    trigger: TaskTriggerDocument, watch: TaskWatch, looked: Proven, now: datetime, *, has_new: bool
) -> None:
    """Note a look at the right thing, and by when the next one is owed."""
    memory = looked.memory
    if watch.blind_told_at is not None:
        lost_at = memory.lost_sight_at
        is_again = lost_at is not None and now - lost_at <= WATCH_LOSSES_COUNT_FOR
        losses = memory.lost_sight + 1 if is_again else 1
        memory = memory.model_copy(update={"lost_sight": losses, "lost_sight_at": now})
    noted = WatchNote(
        source=watch.source,
        every_minutes=watch.every_minutes,
        last_value=looked.value,
        last_checked_at=now,
        blind_reason=None,
        blind_since=None,
        blind_why=None,
        blind_told_at=None,
        offer=None,
        prove_by=prove_by(watch, memory, now),
        memory=memory,
    )
    if has_new:
        noted = noted.model_copy(update={"seen": looked.seen.pack()})
    await task_trigger_repository.note_check(trigger.id, noted)
    await _again_at(trigger, next_look(watch, now))


@unit_of_work
async def _lost(
    trigger: TaskTriggerDocument, watch: TaskWatch, looked: Unproven, now: datetime
) -> None:
    """Note a look that could not tell; the time by which it has to be proven stands."""
    noted = WatchNote(
        blind_reason=looked.reason,
        blind_since=watch.blind_since or now,
        blind_why=looked.why or watch.blind_why,
        offer=looked.offer or watch.offer,
        memory=looked.memory,
    )
    if watch.template is WatchTemplate.UPTIME:
        noted = noted.model_copy(update={"last_value": DOWN})
    await task_trigger_repository.note_check(trigger.id, noted)
    await _again_at(trigger, next_try(watch, now))


@unit_of_work
async def _note_failure(trigger: TaskTriggerDocument, now: datetime) -> None:
    """Note a check that broke on GAIA's side as one that could not tell."""
    held = await _lock(trigger, now)
    if held is None or held[1].watch is None or not is_read_by_code(held[1].watch):
        return
    kept = await task_trigger_repository.kept_of(trigger.id)
    broke = Unproven(BlindReason.UNREACHABLE, "something broke on my side", kept.memory)
    await _lost(held[1], held[1].watch, broke, now)


async def _again_at(trigger: TaskTriggerDocument, at: datetime) -> None:
    await task_trigger_repository.update(
        trigger.id, user_id=trigger.user_id, update=TaskTriggerUpdate(next_fire_at=at)
    )
