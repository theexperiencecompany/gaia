"""The free times a reply may offer: never one that is taken, over, or outside the working day."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.models.calendar_models import GoogleCalendarEventResource
from app.services.calendar_free_times import gaps
from app.utils.timezone import Timezone

pytestmark = pytest.mark.unit

ZONE = Timezone.parse_strict("Asia/Kolkata").tzinfo
#: Friday, 15:10 in Kolkata.
FRIDAY = datetime(2027, 1, 8, 9, 40, tzinfo=UTC)


def _event(start: str, end: str, transparency: str = "opaque") -> GoogleCalendarEventResource:
    key = "dateTime" if "T" in start else "date"
    return GoogleCalendarEventResource.model_validate(
        {"start": {key: start}, "end": {key: end}, "transparency": transparency}
    )


def _said(events: list[GoogleCalendarEventResource], now: datetime = FRIDAY) -> list[str]:
    free = gaps(events, ZONE, now)
    return [f"{starts:%a %H:%M}-{ends:%H:%M}" for starts, ends in free]


def test_today_counts_from_now_and_weekends_do_not_count() -> None:
    assert _said([])[:2] == ["Fri 15:10-19:00", "Mon 09:00-19:00"]
    assert [day.split()[0] for day in _said([])] == ["Fri", "Mon", "Tue", "Wed", "Thu", "Fri"]


def test_a_week_ahead_is_looked_at_and_not_a_day_more() -> None:
    wednesday = FRIDAY + timedelta(days=5)
    assert [day.split()[0] for day in _said([], wednesday)] == [
        "Wed",
        "Thu",
        "Fri",
        "Mon",
        "Tue",
        "Wed",
    ]


def test_meetings_after_hours_and_before_them_take_nothing() -> None:
    free = _said(
        [
            _event("2027-01-11T06:00:00+05:30", "2027-01-11T07:00:00+05:30"),
            _event("2027-01-11T20:00:00+05:30", "2027-01-11T21:00:00+05:30"),
            _event("2027-01-11T21:30:00+05:30", "2027-01-11T22:00:00+05:30"),
        ]
    )
    assert free[1:3] == ["Mon 09:00-19:00", "Tue 09:00-19:00"]


def test_meetings_are_cut_out_whatever_zone_they_are_written_in() -> None:
    free = _said(
        [
            # 11:00 to 12:00 in Kolkata, and one that overlaps it.
            _event("2027-01-11T05:30:00Z", "2027-01-11T06:30:00Z"),
            _event("2027-01-11T11:30:00+05:30", "2027-01-11T13:00:00+05:30"),
            # Inside the one before.
            _event("2027-01-11T11:45:00+05:30", "2027-01-11T12:00:00+05:30"),
        ]
    )
    assert free[1:3] == ["Mon 09:00-11:00", "Mon 13:00-19:00"]


def test_a_gap_too_short_to_meet_in_is_not_offered() -> None:
    free = _said(
        [
            _event("2027-01-11T09:00:00+05:30", "2027-01-11T11:00:00+05:30"),
            _event("2027-01-11T11:29:00+05:30", "2027-01-11T18:30:00+05:30"),
        ]
    )
    assert free[1] == "Mon 18:30-19:00"


def test_a_meeting_over_the_whole_day_leaves_nothing_and_a_note_on_the_day_takes_nothing() -> None:
    free = _said(
        [
            _event("2027-01-11T08:00:00+05:30", "2027-01-11T20:00:00+05:30"),
            _event("2027-01-12", "2027-01-13", transparency="transparent"),
            # A day off, which their calendar shows as busy.
            _event("2027-01-13", "2027-01-14"),
        ]
    )
    assert free[1:3] == ["Tue 09:00-19:00", "Thu 09:00-19:00"]


def test_meetings_end_to_end_leave_what_lies_around_them() -> None:
    free = _said(
        [
            # One that ends as the day opens, and one that starts as it closes.
            _event("2027-01-11T08:00:00+05:30", "2027-01-11T09:00:00+05:30"),
            _event("2027-01-11T19:00:00+05:30", "2027-01-11T20:00:00+05:30"),
            _event("2027-01-12T09:00:00+05:30", "2027-01-12T18:30:00+05:30"),
        ]
    )
    assert free[1:3] == ["Mon 09:00-19:00", "Tue 18:30-19:00"]


def test_an_event_with_no_time_or_half_of_one_takes_nothing() -> None:
    whole = {"dateTime": "2027-01-11T10:00:00+05:30"}
    halves = [
        GoogleCalendarEventResource.model_validate(each)
        for each in (
            {"start": whole},
            {"end": whole},
            {"start": whole, "end": {"date": "2027-01-12"}},
            {"start": {"date": "2027-01-11"}, "end": whole},
        )
    ]
    assert _said(halves)[1] == "Mon 09:00-19:00"


def test_a_meeting_going_on_now_ends_before_the_first_free_time() -> None:
    now = FRIDAY.astimezone(ZONE)
    going = _event((now - timedelta(hours=1)).isoformat(), (now + timedelta(hours=1)).isoformat())
    assert _said([going])[0] == "Fri 16:10-19:00"
