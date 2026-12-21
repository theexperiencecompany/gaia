"""Scheduled-fire identity: apps/api/app/utils/occurrence.py:23 (stamp), :29 (parse), :54 (bounds).

Rule: the second a fire's stamp decodes to is the second its armed instant falls in, so the
claim gate (repositories/reminders.py:165, workflows.py:834) matches the row it was armed for.
Why: when stamp and bounds disagreed, the equality compare matched nothing and the reminder
silently never fired. Callers arm tz-aware instants (scheduler, reminder and todo services).
"""

from datetime import UTC, datetime, timedelta, timezone

from app.utils.occurrence import occurrence_bounds, occurrence_stamp, parse_occurrence_stamp

_ARMING_DAY = datetime(2026, 3, 29, tzinfo=UTC)
_REAL_OFFSETS_MINUTES = (0, 60, 330, 345, 840, -300, -480, -720)


def stamp_decodes_into_its_own_second(seconds: int, microseconds: int, offset_index: int) -> None:
    """Check the decoded stamp of an armed instant lies in that instant's half-open second."""
    assert 0 <= seconds < 86_400
    assert 0 <= microseconds <= 999_999
    assert 0 <= offset_index < len(_REAL_OFFSETS_MINUTES)
    zone = timezone(timedelta(minutes=_REAL_OFFSETS_MINUTES[offset_index]))
    armed = (_ARMING_DAY + timedelta(seconds=seconds, microseconds=microseconds)).astimezone(zone)
    start, end = occurrence_bounds(armed)
    assert start <= armed < end
    fired = parse_occurrence_stamp(occurrence_stamp(armed), "task")
    assert fired is not None
    assert start <= fired < end
