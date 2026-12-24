"""When a watch looks again, and by when it has to be proven or the user hears that GAIA can't see it."""

from datetime import datetime, timedelta
from typing import Final

from app.constants.tasks import (
    UPTIME_PATIENCE,
    WATCH_LOSSES_COUNT_FOR,
    WATCH_PATIENCE,
    WATCH_PATIENCE_MOST,
    WATCH_RETRY_FIRST,
    WATCH_RETRY_MOST,
    WatchTemplate,
)
from app.models.task_models import TaskWatch, WatchNote
from app.models.watch_models import WatchMemory

UP: Final = "up"
DOWN: Final = "down"


def next_look(watch: TaskWatch, now: datetime) -> datetime:
    """Return when a watch looks again after a proven look; a deadline is never slept through."""
    due = now + timedelta(minutes=watch.every_minutes)
    by = watch.condition.reply_by
    return min(due, by) if by is not None and by > now else due


def next_try(watch: TaskWatch, now: datetime) -> datetime:
    """Return when a look that could not tell is made again: soon at first, then less and less often."""
    if watch.template is WatchTemplate.UPTIME:
        return now + timedelta(minutes=watch.every_minutes)
    dark_for = now - (watch.blind_since or now)
    return now + min(max(dark_for, WATCH_RETRY_FIRST), WATCH_RETRY_MOST)


def prove_by(watch: TaskWatch, memory: WatchMemory, now: datetime) -> datetime:
    """Return by when a watch proven now has to be proven again."""
    return next_look(watch, now) + patience(watch, memory, now)


def patience(watch: TaskWatch, memory: WatchMemory, now: datetime) -> timedelta:
    """Return how long a source may be out of sight before the user is told."""
    if watch.template is WatchTemplate.UPTIME:
        return UPTIME_PATIENCE
    lost_at = memory.lost_sight_at
    losses = memory.lost_sight if lost_at and now - lost_at <= WATCH_LOSSES_COUNT_FOR else 0
    return min(WATCH_PATIENCE * 2**losses, WATCH_PATIENCE_MOST)


def first_note(watch: TaskWatch, value: str | None, now: datetime) -> WatchNote:
    """Return what is noted of the look a watch begins with."""
    return WatchNote(
        last_value=value, last_checked_at=now, prove_by=prove_by(watch, WatchMemory(), now)
    )
