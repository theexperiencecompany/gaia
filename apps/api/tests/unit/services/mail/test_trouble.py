"""Why a mail reached nobody, read from the words Gmail and mail servers use for it."""

import pytest

from app.constants.tasks import MailTrouble
from app.models.execute_models import DispatchError, DispatchErrorKind
from app.models.hil_models import MailEnd
from app.services.mail.trouble import ReturnedMail, refused, returned_mail, trouble_in, went_out

GMAILS = "Mail Delivery Subsystem <mailer-daemon@googlemail.com>"
NOT_FOUND = (
    "Address not found\n\nYour message wasn't delivered to jonas@erstmarkt.example because the "
    "address couldn't be found, or is unable to receive mail.\n\nThe response was:\n"
    "550 5.1.1 The email account that you tried to reach does not exist."
)


def _notice(**fields: object) -> dict[str, object]:
    return {
        "sender": GMAILS,
        "subject": "Delivery Status Notification (Failure)",
        "message_text": NOT_FOUND,
        "thread_id": "t-1",
        **fields,
    }


@pytest.mark.parametrize(
    ("said", "trouble"),
    [
        ("550 5.1.1 NoSuchUser", MailTrouble.NO_SUCH_ADDRESS),
        ("Invalid To header", MailTrouble.NO_SUCH_ADDRESS),
        ("552 5.2.2 The recipient's inbox is out of storage", MailTrouble.INBOX_FULL),
        ("Recipient inbox full", MailTrouble.INBOX_FULL),
        ("552-5.3.4 Your message exceeded the size limits", MailTrouble.TOO_LARGE),
        ("You have reached a sending limit", MailTrouble.LIMIT),
        ("User-rate limit exceeded. Retry after 9:00", MailTrouble.LIMIT),
        ("550 5.7.1 Our policy does not allow this", MailTrouble.TURNED_AWAY),
        ("Message blocked", MailTrouble.TURNED_AWAY),
        ("Backend Error", None),
        ("", None),
    ],
)
def test_the_trouble_is_named_from_the_words_and_never_guessed(
    said: str, trouble: MailTrouble | None
) -> None:
    assert trouble_in(said) is trouble


@pytest.mark.parametrize(
    ("event", "returned"),
    [
        (
            _notice(),
            ReturnedMail(
                thread_id="t-1", address="jonas@erstmarkt.example", why=MailTrouble.NO_SUCH_ADDRESS
            ),
        ),
        # Another server's notice comes on a thread of its own and names the address in a header.
        (
            _notice(
                sender="postmaster@erstmarkt.example",
                subject="Undeliverable: Seed round",
                message_text="Remote server returned '552 5.2.2 mailbox full'",
                thread_id="t-9",
                payload={
                    "headers": [{"name": "X-Failed-Recipients", "value": "Jonas@Erstmarkt.example"}]
                },
            ),
            ReturnedMail(
                thread_id="t-9", address="jonas@erstmarkt.example", why=MailTrouble.INBOX_FULL
            ),
        ),
        # Gmail keeps trying: nothing has come back.
        (
            _notice(
                subject="Delivery Status Notification (Delay)",
                message_text="Delivery incomplete. Gmail will retry for 46 more hours.",
            ),
            None,
        ),
        (_notice(sender="Jonas <jonas@erstmarkt.example>"), None),
        (
            _notice(
                sender="postmaster@erstmarkt.example",
                subject="Weekly report",
                message_text="All good",
            ),
            None,
        ),
        (_notice(sender=None), None),
        ({"payload": "not a message"}, None),
    ],
    ids=[
        "address not found",
        "from their server",
        "still trying",
        "a person",
        "a report",
        "nobody",
        "unreadable",
    ],
)
def test_only_a_notice_that_a_mail_was_given_up_brings_it_back(
    event: dict[str, object], returned: ReturnedMail | None
) -> None:
    assert returned_mail(event) == returned


@pytest.mark.parametrize(
    "output",
    [
        {"id": "m1", "threadId": "t-1"},
        {"data": {"id": "m1", "threadId": "t-1"}},
        {"data": {"response_data": {"threadId": "t-1"}}},
        '{"successful": true, "data": {"thread_id": "t-1"}}',
    ],
)
def test_where_a_mail_went_out_is_read_from_every_way_gmails_tools_answer(output: object) -> None:
    assert went_out(output) == MailEnd(thread_id="t-1")


@pytest.mark.parametrize("output", ["sent as m1", None, ["m1"]])
def test_a_mail_that_went_out_nobody_knows_where_still_went_out(output: object) -> None:
    assert went_out(output) == MailEnd()


@pytest.mark.parametrize(
    ("kind", "detail", "why"),
    [
        (DispatchErrorKind.TIMEOUT, "address not found", MailTrouble.UNSURE),
        (DispatchErrorKind.ACCOUNT_EXPIRED, "", MailTrouble.SIGNED_OUT),
        (DispatchErrorKind.INVALID_ARGS, "Invalid To header", MailTrouble.NO_SUCH_ADDRESS),
        (DispatchErrorKind.INVALID_ARGS, "Backend Error", None),
    ],
)
def test_a_refusal_says_why_the_mail_never_went_out(
    kind: DispatchErrorKind, detail: str, why: MailTrouble | None
) -> None:
    error = DispatchError(kind=kind, detail=detail, hint="")
    assert refused(error) == MailEnd(is_undelivered=True, why=why)
