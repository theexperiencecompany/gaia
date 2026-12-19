"""Fixed-offset timezones: Timezone.try_parse, apps/api/app/utils/timezone.py:110, and _offset_value (:41).

Rule: every quarter-hour UTC offset from -12:00 to +14:00 (the range every real zone falls in)
parses as ±HH:MM to a zone with exactly that offset, and renders back to the same text.
Why: a user's home zone drives when reminders, briefings and quiet hours fire; a misparsed
offset shifts every one of them, and an unparsed one falls back to UTC silently.
"""

from datetime import UTC, datetime, timedelta

from app.utils.timezone import Timezone, _offset_value

# Every quarter hour from -12:00 (Baker Island) to +14:00 (Kiribati): each real zone's offset is one.
_REAL_OFFSETS_MINUTES = tuple(range(-12 * 60, 14 * 60 + 1, 15))


def offset_round_trips(offset_index: int) -> None:
    """Check a real-world ±HH:MM offset parses to its exact offset and renders back unchanged."""
    assert 0 <= offset_index < len(_REAL_OFFSETS_MINUTES)
    offset_minutes = _REAL_OFFSETS_MINUTES[offset_index]
    sign = "-" if offset_minutes < 0 else "+"
    hours, minutes = divmod(abs(offset_minutes), 60)
    text = f"{sign}{hours:02d}:{minutes:02d}"
    parsed = Timezone.try_parse(text)
    assert parsed is not None
    assert parsed.tzinfo.utcoffset(datetime(2026, 1, 1, tzinfo=UTC)) == timedelta(
        minutes=offset_minutes
    )
    assert _offset_value(offset_minutes * 60) == text
