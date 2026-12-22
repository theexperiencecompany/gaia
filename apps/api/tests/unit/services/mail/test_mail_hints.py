"""Deterministic area hints over fetched mail: a nudge to look, never a verdict or action."""

from app.services.mail.mail_hints import mail_hints


def test_action_mail_hints_its_own_areas():
    hints = mail_hints(
        subject="Invoice overdue",
        body="Payment due on 2026-04-01. Your tracking number is 1Z999.",
    )

    assert "money:payment" in hints
    assert "shipping:package" in hints


def test_a_plain_newsletter_hints_nothing():
    hints = mail_hints(
        subject="This week in AI",
        snippet="Markets rose today. Read more on our site.",
        body="Five product updates and a podcast episode.",
    )

    assert hints == ()


def test_a_hint_is_a_string_tag_and_does_not_duplicate():
    hints = mail_hints(
        subject="Package delivered: tracking number 1Z999", body="Package out for delivery."
    )

    assert hints.count("shipping:package") == 1


def test_hints_match_across_field_boundaries_and_ignore_none_body():
    # Joined with real whitespace: one phrase split between subject and snippet still matches.
    assert "money:payment" in mail_hints(subject="Payment", snippet="due now")
    assert "crm:lead" in mail_hints(subject="New lead", snippet="", body=None)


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
    assert "money:payment" not in deal
