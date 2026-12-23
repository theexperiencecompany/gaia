"""When a followed thread is looked at again, and the day GAIA lets it go."""

from datetime import date, datetime, time, timedelta, tzinfo

from app.constants.mail_threads import NUDGE_AFTER_BUSINESS_DAYS, NUDGE_HOUR, THREAD_QUIET
from app.models.mail_thread_models import ThreadState

_SATURDAY = 5


def nudge_at(asked_at: datetime, now: datetime, zone: tzinfo) -> datetime:
    """Return when an unanswered message of the user's is nudged: some business days on, in the morning.

    One already that old is nudged the next business morning.
    """
    day, left = asked_at.astimezone(zone).date(), NUDGE_AFTER_BUSINESS_DAYS
    while left:
        day += timedelta(days=1)
        left -= day.weekday() < _SATURDAY
    while (at := _morning(day, zone)) <= now or day.weekday() >= _SATURDAY:
        day += timedelta(days=1)
    return at


def _morning(day: date, zone: tzinfo) -> datetime:
    return datetime.combine(day, time(NUDGE_HOUR), tzinfo=zone)


def closes_at(
    state: ThreadState,
    now: datetime,
    zone: tzinfo,
    *,
    act_by: date | None = None,
    nudge: datetime | None = None,
) -> datetime:
    """Return when a thread with no more news is let go.

    A wait lasts past its nudge, and a reply that is owed past its deadline. Something to do is over
    the day after its deadline, however soon or far off that is.
    """
    if state is ThreadState.WAITING_FOR_REPLY and nudge is not None:
        return max(nudge, now) + THREAD_QUIET
    if act_by is None:
        return now + THREAD_QUIET
    over = datetime.combine(act_by + timedelta(days=2), time.min, tzinfo=zone)
    if state is ThreadState.ACTION_NEEDED and over > now:
        return over
    return max(over, now + THREAD_QUIET)
