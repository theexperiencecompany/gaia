"""The .ics parser: VEVENTs become typed events; malformed files are skipped, never invented."""

from datetime import UTC, datetime, timedelta

from app.services.calendar.ics import parse_ics

ICS_TIMED = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:invite-42@example.com\r\n"
    "SUMMARY:Kickoff with Dana\r\n"
    "DTSTART:20260120T150000Z\r\n"
    "DTEND:20260120T160000Z\r\n"
    "LOCATION:Office 4\\, Room 2\r\n"
    "ORGANIZER:mailto:dana@bigcorp.com\r\n"
    "ATTENDEE;CN=Dana:mailto:dana@bigcorp.com\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)


def test_parse_ics_timed_event():
    events = parse_ics(ICS_TIMED)
    assert len(events) == 1
    event = events[0]
    assert event.uid == "invite-42@example.com"
    assert event.summary == "Kickoff with Dana"
    assert event.start == datetime(2026, 1, 20, 15, 0, tzinfo=UTC)
    assert event.end == datetime(2026, 1, 20, 16, 0, tzinfo=UTC)
    assert event.location == "Office 4, Room 2"
    assert event.organizer_email == "dana@bigcorp.com"
    assert event.attendee_emails == ("dana@bigcorp.com",)
    assert event.cancelled is False


def test_parse_ics_all_day_and_cancelled():
    text = (
        "BEGIN:VEVENT\n"
        "UID:holiday-1\n"
        "SUMMARY:Trip offsite\n"
        "DTSTART;VALUE=DATE:20260201\n"
        "DTEND;VALUE=DATE:20260203\n"
        "STATUS:CANCELLED\n"
        "END:VEVENT\n"
    )
    (event,) = parse_ics(text)
    assert event.all_day is True
    assert event.start == datetime(2026, 2, 1, tzinfo=UTC)
    assert event.end == datetime(2026, 2, 3, tzinfo=UTC)
    assert event.cancelled is True


def test_parse_ics_with_tzid_reads_the_local_time():
    text = (
        "BEGIN:VEVENT\n"
        "UID:tz-1\n"
        "SUMMARY:Lunch\n"
        "DTSTART;TZID=Asia/Kolkata:20260120T150000\n"
        "END:VEVENT\n"
    )
    (event,) = parse_ics(text)
    assert event.start is not None
    assert event.start.utcoffset() is not None
    assert event.start.hour == 15
    assert event.end == event.start + timedelta(days=1)


def test_a_vevent_without_a_start_is_skipped():
    text = "BEGIN:VEVENT\nUID:bad-1\nSUMMARY:No time\nEND:VEVENT\n"

    assert parse_ics(text) == []
