"""The times a user is free at, to be picked as the answer to a question about when."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from itertools import groupby

from app.constants.tasks import ASK_SLOTS_A_DAY, ASK_SLOTS_APART
from app.memory.user_time import resolve_user_timezone
from app.models.task_ask_models import AskDay, AskFreeTimes, AskSlot
from app.services.calendar_events import Span
from app.services.calendar_free_times import free_times
from app.services.tasks.asks import asks_of
from app.services.tasks.errors import nothing_asked


async def times_for(user_id: str, task_id: str) -> AskFreeTimes:
    """Return when the user is free for what a task asks a time for; raise when it asks for none right now."""
    now = datetime.now(UTC)
    ask = (await asks_of(user_id, now)).get(task_id)
    if ask is None or ask.takes_minutes is None:
        raise nothing_asked()
    zone = (await resolve_user_timezone(user_id)).tzinfo
    free = await free_times(user_id, zone, now)
    starts = starts_in(free or [], timedelta(minutes=ask.takes_minutes))
    return AskFreeTimes(
        days=[
            AskDay(
                weekday=f"{day:%A}",
                day=f"{day:%b %-d}",
                slots=[
                    AskSlot(label=_clock(at), words=f"{at:%a, %b %-d}, {_clock(at)}")
                    for at in _few_of(list(times))
                ],
            )
            for day, times in groupby(starts, key=datetime.date)
        ],
        is_calendar_read=free is not None,
    )


def _few_of(times: list[datetime]) -> list[datetime]:
    """Return a day's times, only those on the full hour when it has more than can be looked over."""
    hours = [at for at in times if at.minute == 0]
    return hours if len(times) > ASK_SLOTS_A_DAY and hours else times


def _clock(at: datetime) -> str:
    return f"{at:%-I:%M %p}" if at.minute else f"{at:%-I %p}"


def starts_in(free: Sequence[Span], takes: timedelta) -> list[datetime]:
    """Return every full or half hour from which something of this length fits, on the clock free is told in."""
    starts: list[datetime] = []
    for since, until in free:
        midnight = since.replace(hour=0, minute=0, second=0, microsecond=0)
        slots_gone = -((midnight - since) // ASK_SLOTS_APART)
        at = midnight + slots_gone * ASK_SLOTS_APART
        while at + takes <= until:
            starts.append(at)
            at += ASK_SLOTS_APART
    return starts
