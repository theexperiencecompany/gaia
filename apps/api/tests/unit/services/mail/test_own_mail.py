"""Which mail is GAIA's own: only what comes from an address this deployment sends from."""

from __future__ import annotations

import pytest

from app.config.settings import settings
from app.constants.email import FOUNDER_SENDER, GAIA_MAIL_HEADER, SUPPORT_SENDER
from app.models.composio_schemas.gmail import GmailHeader
from app.services.mail.own_mail import mailbox, sent_by_gaia

pytestmark = pytest.mark.unit

STAMP = [GmailHeader(name=GAIA_MAIL_HEADER.lower(), value="1")]


def test_a_stranger_cannot_pass_for_gaia_by_adding_its_header() -> None:
    """Any sender can add the header; the desk would then drop their mail unread."""
    assert sent_by_gaia("Priya <priya@lakeside.in>", STAMP) is False


def test_the_founders_own_letters_are_a_persons_and_the_apps_are_gaias() -> None:
    assert sent_by_gaia(FOUNDER_SENDER, []) is False
    assert sent_by_gaia(FOUNDER_SENDER, STAMP) is True


def test_support_and_the_deployments_own_sender_are_gaias_without_the_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "EMAIL_FROM", "GAIA <hello@gaia.selfhost.example>")
    assert sent_by_gaia(SUPPORT_SENDER, []) is True
    assert sent_by_gaia("Hello@gaia.selfhost.example", []) is True


@pytest.mark.parametrize(
    ("sender", "address"),
    [("Priya <Priya@X.co>", "priya@x.co"), (" a@b.co ", "a@b.co"), ("nobody", "nobody")],
)
def test_an_address_is_read_out_of_a_from_line(sender: str, address: str) -> None:
    assert mailbox(sender) == address
