"""How the agent reads one Google Calendar event, and what a change to one writes."""

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.models.calendar_models import GoogleCalendarEventDateTime, GoogleCalendarEventResource
from app.services.calendar_events import busy_hours, free_time, guest_list, moved_bounds, read_event


def _event(**fields: Any) -> GoogleCalendarEventResource:
    return GoogleCalendarEventResource.model_validate(fields)


def _timed(start: str, end: str, **fields: Any) -> GoogleCalendarEventResource:
    return _event(
        start={"dateTime": f"2026-03-15T{start}:00Z"},
        end={"dateTime": f"2026-03-15T{end}:00Z"},
        **fields,
    )


class TestReadEvent:
    def test_a_block_of_their_own_says_only_when_and_where_it_is_kept(self) -> None:
        block = _timed("09:00", "10:00", id="b1", summary="Focus", calendarId="c1")

        assert read_event(block, {"c1": "Work"}) == {
            "id": "b1",
            "calendar_id": "c1",
            "calendar_name": "Work",
            "summary": "Focus",
            "start_time": "2026-03-15T09:00:00Z",
            "end_time": "2026-03-15T10:00:00Z",
        }

    def test_a_whole_day_is_told_by_its_dates_and_an_unnamed_event_as_untitled(self) -> None:
        read = read_event(_event(start={"date": "2026-03-15"}, end={"date": "2026-03-16"}), {})

        assert (read["start_time"], read["end_time"]) == ("2026-03-15", "2026-03-16")
        assert read["summary"] == "No Title"

    @pytest.mark.parametrize(
        ("fields", "says"),
        [
            ({"transparency": "transparent"}, {"leaves_time_free": True}),
            (
                {
                    "transparency": "transparent",
                    "attendees": [{"self": True, "responseStatus": "declined"}],
                },
                {"your_answer": "declined"},
            ),
            ({"recurrence": ["RRULE:FREQ=DAILY"]}, {"repeats": True}),
            ({"recurringEventId": "series"}, {"repeats": True}),
        ],
    )
    def test_it_says_what_sets_an_event_apart(
        self, fields: dict[str, Any], says: dict[str, Any]
    ) -> None:
        plain = read_event(_timed("09:00", "10:00"), {})

        assert read_event(_timed("09:00", "10:00", **fields), {}) == {**plain, **says}

    def test_long_notes_are_cut_to_a_line(self) -> None:
        read = read_event(_timed("09:00", "10:00", description="word\n " * 200), {})

        assert len(read["notes"]) <= 300
        assert read["notes"].endswith("word…")


class TestBusyHours:
    def test_an_overlap_counts_once(self) -> None:
        overlapping = [_timed("16:00", "17:00"), _timed("16:30", "17:15"), _timed("16:10", "16:20")]

        assert busy_hours(overlapping) == pytest.approx(1.2, abs=0.05)

    def test_apart_events_add_up_and_a_whole_day_takes_no_hours(self) -> None:
        day = _event(start={"date": "2026-03-15"}, end={"date": "2026-03-16"})

        assert busy_hours([_timed("13:00", "14:00"), _timed("09:00", "10:30"), day]) == 2.5

    def test_a_declined_event_takes_none(self) -> None:
        declined = _timed(
            "09:00", "10:00", attendees=[{"self": True, "responseStatus": "declined"}]
        )

        assert busy_hours([declined]) == 0


class TestFreeTime:
    ZONE = ZoneInfo("America/New_York")

    def _free(self, events: list[GoogleCalendarEventResource], minutes: int = 30) -> list[str]:
        """Return the free stretches of 9:00 to 17:00 by the user's clock, as "9:00-10:00"."""
        start = datetime(2026, 3, 16, 9, tzinfo=self.ZONE)
        found = free_time(events, start, start + timedelta(hours=8), timedelta(minutes=minutes))
        return [
            "-".join(f"{datetime.fromisoformat(at):%H:%M}" for at in (each["start"], each["end"]))
            for each in found
        ]

    def _meeting(self, start: str, end: str, **fields: Any) -> GoogleCalendarEventResource:
        return _event(
            start={"dateTime": f"2026-03-16T{start}:00-04:00"},
            end={"dateTime": f"2026-03-16T{end}:00-04:00"},
            **fields,
        )

    def test_it_is_what_no_calendar_takes(self) -> None:
        work = self._meeting("15:30", "16:15", calendarId="work")
        personal = self._meeting("16:00", "16:30", calendarId="personal")

        assert self._free([personal, work]) == ["09:00-15:30", "16:30-17:00"]

    def test_a_gap_shorter_than_asked_is_left_out(self) -> None:
        meetings = [self._meeting("09:00", "12:00"), self._meeting("12:20", "16:00")]

        assert self._free(meetings) == ["16:00-17:00"]
        assert self._free(meetings, minutes=20) == ["12:00-12:20", "16:00-17:00"]

    def test_what_runs_past_the_edges_takes_only_what_is_inside(self) -> None:
        assert self._free([self._meeting("08:00", "10:00"), self._meeting("16:00", "18:00")]) == [
            "10:00-16:00"
        ]

    def test_a_declined_meeting_leaves_the_time_free(self) -> None:
        declined = {"attendees": [{"self": True, "responseStatus": "declined"}]}

        assert self._free([self._meeting("10:00", "11:00", **declined)]) == ["09:00-17:00"]

    @pytest.mark.parametrize(("hours", "is_long_enough"), [(23, True), (24, False)])
    def test_a_day_the_clock_jumps_on_is_an_hour_shorter(
        self, hours: int, is_long_enough: bool
    ) -> None:
        start = datetime(2026, 3, 8, tzinfo=self.ZONE)

        free = free_time([], start, datetime(2026, 3, 9, tzinfo=self.ZONE), timedelta(hours=hours))

        assert bool(free) is is_long_enough

    def test_a_whole_day_away_leaves_none(self) -> None:
        away = _event(start={"date": "2026-03-16"}, end={"date": "2026-03-17"})

        assert self._free([away]) == []


class TestMovedBounds:
    def test_nothing_new_writes_nothing(self) -> None:
        assert moved_bounds(_timed("09:00", "10:00"), None, None) == {}

    def test_a_new_end_alone_leaves_the_start(self) -> None:
        end = GoogleCalendarEventDateTime(dateTime="2026-03-15T11:00:00Z")

        assert moved_bounds(_timed("09:00", "10:00"), None, end) == {
            "end": {"dateTime": "2026-03-15T11:00:00Z"}
        }

    def test_a_timed_event_given_only_a_day_lasts_that_day(self) -> None:
        moved = moved_bounds(
            _timed("09:00", "10:00"), GoogleCalendarEventDateTime(date="2026-03-20"), None
        )

        assert moved == {
            "start": {"dateTime": None, "date": "2026-03-20"},
            "end": {"dateTime": None, "date": "2026-03-21"},
        }


def test_the_user_stays_on_a_list_that_forgot_them_and_a_guest_left_out_goes() -> None:
    me = {"email": "me@x.io", "self": True, "responseStatus": "accepted"}
    stored = _event(attendees=[me, {"email": "dana@x.io", "responseStatus": "accepted"}])

    assert guest_list(stored, ["omar@x.io"]) == [me, {"email": "omar@x.io"}]
    assert guest_list(stored, ["ME@x.io"]) == [me]
