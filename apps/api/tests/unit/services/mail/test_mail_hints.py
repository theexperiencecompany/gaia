"""Deterministic area hints over fetched mail: a nudge to look, never a verdict or action."""

from app.services.mail.mail_hints import mail_hints


def test_a_flight_confirmation_carries_calendar_booking_and_date_hints():
    hints = mail_hints(
        subject="Your flight booking confirmed",
        body="Confirmation number: ZKX4PD. Flight AA100 departs 2026-03-02T09:30:00Z.",
    )

    assert "calendar:flight" in hints
    assert "calendar:booking" in hints
    assert "calendar:has_date" in hints
    assert "calendar:invite_file" not in hints


def test_a_person_meeting_request_carries_calendar_meeting_and_date_hints():
    hints = mail_hints(
        subject="Call next week?",
        body="Can we meet 2026-01-20T15:00:00Z to talk renewals? Are you free then?",
    )

    assert "calendar:meeting" in hints
    assert "calendar:has_date" in hints


def test_an_ics_attachment_hints_the_invite_file():
    assert "calendar:invite_file" in mail_hints(
        subject="Invitation", attachment_names=["invite.ics"]
    )
    assert "calendar:invite_file" in mail_hints(
        subject="Invitation", attachment_types=["text/calendar; method=REQUEST"]
    )


def test_general_action_mail_hints_its_own_areas():
    hints = mail_hints(
        subject="Invoice overdue",
        body="Payment due on 2026-04-01. Your tracking number is 1Z999.",
    )

    assert "money:payment" in hints
    assert "shipping:package" in hints
    assert "calendar:has_date" in hints


def test_a_plain_newsletter_hints_nothing():
    hints = mail_hints(
        subject="This week in AI",
        snippet="Markets rose today. Read more on our site.",
        body="Five product updates and a podcast episode.",
    )

    assert hints == ()


def test_a_hint_is_a_string_tag_and_does_not_duplicate():
    hints = mail_hints(subject="Booking confirmation: confirmation number 42", body="booked")

    assert hints.count("calendar:booking") == 1


def test_a_lead_or_deal_mail_hints_the_crm_area_not_a_specific_app():
    hints = mail_hints(
        subject="New lead from website form",
        body="Jane Doe at Acme asked for a demo of our enterprise plan.",
    )

    assert "crm:lead" in hints
    assert "crm:deal" not in hints
    deal = mail_hints(
        subject="BigCorp renewal",
        body="The deal BigCorp Enterprise moves to Negotiation; contract attached.",
    )
    assert "crm:deal" in deal
    assert "calendar:booking" not in deal
