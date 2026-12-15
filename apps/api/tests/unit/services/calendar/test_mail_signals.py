"""Deterministic calendar hints over fetched mail: a nudge to look, never a verdict."""

from app.constants.calendar import CalendarHint
from app.services.calendar.mail_signals import calendar_hints


def test_a_flight_confirmation_carries_flight_booking_and_date_hints():
    hints = calendar_hints(
        subject="Your flight booking confirmed",
        body="Confirmation number: ZKX4PD. Flight AA100 departs 2026-03-02T09:30:00Z.",
    )

    assert CalendarHint.FLIGHT in hints
    assert CalendarHint.BOOKING in hints
    assert CalendarHint.HAS_DATE in hints
    assert CalendarHint.INVITE_FILE not in hints


def test_a_person_meeting_request_carries_meeting_and_date_hints():
    hints = calendar_hints(
        subject="Call next week?",
        body="Can we meet 2026-01-20T15:00:00Z to talk renewals? Are you free then?",
    )

    assert CalendarHint.MEETING in hints
    assert CalendarHint.HAS_DATE in hints


def test_an_ics_attachment_hints_invite_file():
    hints = calendar_hints(subject="Invitation", attachment_names=["invite.ics"])

    assert hints == (CalendarHint.INVITE_FILE,)


def test_a_plain_newsletter_hints_nothing_calendar_shaped():
    hints = calendar_hints(
        subject="This week in AI",
        snippet="Markets rose today. Read more on our site.",
        body="Five product updates and a podcast episode.",
    )

    assert hints == ()


def test_month_day_and_clock_words_count_as_a_date_hint():
    assert CalendarHint.HAS_DATE in calendar_hints(subject="Lunch on January 20")
    assert CalendarHint.HAS_DATE in calendar_hints(subject="Standup at 3pm")
