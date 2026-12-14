"""Mail extraction: confirmation mail and .ics invites become typed bookings, or nothing."""

from datetime import UTC, datetime

from app.services.calendar.mail_extract import (
    BookingKind,
    booking_from_ics,
    extract_booking,
    parse_ics,
)

NOW = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)


def test_flight_confirmation_from_provider_is_provider_confirmed():
    booking = extract_booking(
        sender="Airline Notifications <noreply@airline.example>",
        subject="Your flight booking confirmed",
        body=(
            "Booking confirmed. Confirmation number: ZKX4PD\n"
            "Flight AA100 departs 2026-03-02T09:30:00Z\n"
            "Arrives 2026-03-02T12:45:00Z\n"
        ),
        now=NOW,
    )
    assert booking is not None
    assert booking.kind is BookingKind.FLIGHT
    assert booking.provider_confirmed is True
    assert booking.confirmation_ref == "ZKX4PD"
    assert booking.start == datetime(2026, 3, 2, 9, 30, tzinfo=UTC)
    assert booking.end == datetime(2026, 3, 2, 12, 45, tzinfo=UTC)


def test_hotel_confirmation_date_only_is_all_day():
    booking = extract_booking(
        sender="Bookings <reservations@hotel.example>",
        subject="Hotel booking confirmed",
        body="Your reservation is confirmed.\nCheck-in: 2026-04-10\nBooking reference HT-99120\n",
        now=NOW,
    )
    assert booking is not None
    assert booking.kind is BookingKind.HOTEL
    assert booking.all_day is True
    assert booking.start == datetime(2026, 4, 10, tzinfo=UTC)


def test_person_meeting_request_is_not_provider_confirmed():
    booking = extract_booking(
        sender="Arjun Mehta <arjun@bigcorp.com>",
        subject="Call next week?",
        body="Can we meet 2026-01-20T15:00:00Z to talk renewals? Are you free then?",
        now=NOW,
    )
    assert booking is not None
    assert booking.kind is BookingKind.MEETING_REQUEST
    assert booking.provider_confirmed is False
    assert booking.organizer_email == "arjun@bigcorp.com"


def test_booking_change_and_cancel_kinds_win_over_flight():
    changed = extract_booking(
        sender="Airline <noreply@airline.example>",
        subject="Flight changed",
        body="Your flight has been rescheduled. Confirmation number: ZKX4PD\n"
        "New departure 2026-03-03T10:00:00Z\n",
        now=NOW,
    )
    cancelled = extract_booking(
        sender="Hotel <reservations@hotel.example>",
        subject="Reservation cancelled",
        body="Your booking is cancelled. Booking reference HT-99120\n",
        now=NOW,
    )
    assert changed is not None and changed.kind is BookingKind.BOOKING_CHANGE
    assert changed.confirmation_ref == "ZKX4PD"
    assert cancelled is not None and cancelled.kind is BookingKind.BOOKING_CANCELLED
    assert cancelled.confirmation_ref == "HT-99120"


def test_plain_mail_with_no_booking_shape_extracts_nothing():
    assert (
        extract_booking(
            sender="News <news@paper.example>",
            subject="Morning headlines",
            body="Markets rose today. Read more on our site.",
            now=NOW,
        )
        is None
    )


def test_confirmation_without_any_time_extracts_nothing():
    assert (
        extract_booking(
            sender="Airline <noreply@airline.example>",
            subject="Your flight booking confirmed",
            body="Booking confirmed. Confirmation number: ZKX4PD. See the app for details.",
            now=NOW,
        )
        is None
    )


def test_long_form_date_with_time_parses():
    booking = extract_booking(
        sender="Clinic <appointments@clinic.example>",
        subject="Appointment confirmed",
        body="Your appointment is confirmed for 20 January 2026 at 09:30. Confirmation: AP-778\n",
        now=NOW,
    )
    assert booking is not None
    assert booking.kind is BookingKind.APPOINTMENT
    assert booking.start == datetime(2026, 1, 20, 9, 30, tzinfo=UTC)
    assert booking.end is not None and booking.end > booking.start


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


def test_booking_from_ics_is_a_proposal_not_provider_confirmed():
    booking = booking_from_ics(parse_ics(ICS_TIMED)[0])
    assert booking.kind is BookingKind.ICS_EVENT
    assert booking.provider_confirmed is False
    assert booking.organizer_email == "dana@bigcorp.com"
    assert booking.confirmation_ref == "invite-42@example.com"
