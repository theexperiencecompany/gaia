"""A support request's emails, read from the stored row and rendered by the real senders and templates."""

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.outbox import OutboxEffect
from app.models.support_models import SupportAttachment, SupportRequestDocument, SupportRequestType
from app.models.user_models import UserDocument
from app.services.outbox.effects import EFFECTS

REQUEST_ID = "5c1f9a52-0000-4000-8000-000000000001"
USER_ID = "6ac74a19fa5dfaf1f5770471"
TICKET_ID = "GAIA-20260320-ABCD1234"
TEAM = ["support@heygaia.io", "founder@heygaia.io"]
UNVERIFIED = "Unverified address"
FILE_URL = "https://files.example.com/support/screenshot.png"
OWED = {"request_id": REQUEST_ID, "ticket_id": TICKET_ID, "support_emails": TEAM}
REQUEST = SupportRequestDocument(
    id=REQUEST_ID,
    ticket_id=TICKET_ID,
    user_id=USER_ID,
    user_email="user@example.com",
    user_name="Test User",
    type=SupportRequestType.SUPPORT,
    title="Cannot log in",
    description="The login page keeps spinning forever.",
    created_at=datetime(2026, 3, 20, tzinfo=UTC),
    attachments=[
        SupportAttachment(
            filename="screenshot.png", file_size=3, content_type="image/png", file_url=FILE_URL
        )
    ],
)


@pytest.fixture
def stored() -> Iterator[AsyncMock]:
    with patch("app.services.email.support_delivery.support_request_repository") as repository:
        repository.get = AsyncMock(return_value=REQUEST)
        yield repository.get


@pytest.fixture(autouse=True)
def account() -> Iterator[AsyncMock]:
    with patch("app.services.email.support_delivery.user_repository") as repository:
        repository.get = AsyncMock(return_value=UserDocument(id=USER_ID, email="user@example.com"))
        yield repository.get


@pytest.fixture
def send_email() -> Iterator[AsyncMock]:
    with patch("app.services.email.senders.send_email", new_callable=AsyncMock) as send:
        yield send


async def _run() -> None:
    await EFFECTS[OutboxEffect.SUPPORT_EMAILS](OWED)


async def test_each_support_address_and_the_requester_get_their_own_email(
    stored: AsyncMock, send_email: AsyncMock
) -> None:
    await _run()

    stored.assert_awaited_once_with(REQUEST_ID)
    first, second, confirmation = (call.args[0] for call in send_email.await_args_list)
    assert [first.to, second.to, confirmation.to] == [[TEAM[0]], [TEAM[1]], ["user@example.com"]]
    assert first.reply_to == "user@example.com"
    assert first.subject.startswith(f"[{TICKET_ID}]")
    assert FILE_URL in first.html
    assert UNVERIFIED not in first.html
    assert confirmation.subject == f"[{TICKET_ID}] Your support request has been received"
    for own in ("Test User", "Cannot log in", "The login page keeps spinning forever."):
        assert own in confirmation.html


async def test_each_email_is_keyed_by_ticket_and_recipient_and_owned_by_the_requester(
    stored: AsyncMock, send_email: AsyncMock
) -> None:
    await _run()

    sent = [
        (call.args[0].idempotency_key, call.kwargs["user_id"])
        for call in send_email.await_args_list
    ]
    assert sent == [
        (f"support-email:{TICKET_ID}:{TEAM[0]}", None),
        (f"support-email:{TICKET_ID}:{TEAM[1]}", None),
        (f"support-email:{TICKET_ID}:user", USER_ID),
    ]


async def test_an_account_without_a_name_is_addressed_as_user(
    stored: AsyncMock, send_email: AsyncMock, account: AsyncMock
) -> None:
    stored.return_value = REQUEST.model_copy(update={"user_name": None})

    await _run()

    account.assert_awaited_once_with(USER_ID)
    assert "Thanks for reaching out, User" in send_email.await_args_list[-1].args[0].html


TYPED = REQUEST.model_copy(
    update={
        "user_email": "stranger@example.com",
        "user_name": "Claim http://evil.test/name",
        "title": "Claim http://evil.test/title",
        "description": "Claim http://evil.test/description",
        "type": SupportRequestType.FEATURE,
    }
)


@pytest.mark.parametrize(
    ("user_id", "owner"),
    [
        pytest.param(None, None, id="visitor"),
        pytest.param(USER_ID, "user@example.com", id="not-the-account-address"),
        pytest.param(USER_ID, None, id="account-gone"),
    ],
)
async def test_a_typed_address_gets_only_fixed_text_and_the_ticket_number(
    stored: AsyncMock,
    send_email: AsyncMock,
    account: AsyncMock,
    user_id: str | None,
    owner: str | None,
) -> None:
    stored.return_value = TYPED.model_copy(update={"user_id": user_id})
    account.return_value = UserDocument(id=USER_ID, email=owner) if owner else None

    await _run()

    call = send_email.await_args_list[-1]
    confirmation = call.args[0]
    assert confirmation.to == ["stranger@example.com"]
    assert confirmation.subject == f"[{TICKET_ID}] GAIA got your message"
    assert f"<strong>{TICKET_ID}</strong>" in confirmation.html
    assert "within 24 hours" in confirmation.html
    for typed in ("evil.test", "Claim", "screenshot.png", FILE_URL, "eature"):
        assert typed not in confirmation.subject + confirmation.html
    assert call.kwargs["user_id"] == user_id


async def test_the_team_copy_of_a_typed_address_carries_everything_marked_unverified(
    stored: AsyncMock, send_email: AsyncMock
) -> None:
    stored.return_value = TYPED.model_copy(update={"user_id": None})

    await _run()

    team = send_email.await_args_list[0].args[0]
    assert team.reply_to == "stranger@example.com"
    assert "Claim http://evil.test/title" in team.subject
    for submitted in (TYPED.user_name, TYPED.title, TYPED.description, TYPED.user_email, FILE_URL):
        assert submitted in team.html
    assert UNVERIFIED in team.html


async def test_a_request_that_is_not_stored_fails_loud_and_mails_nobody(
    stored: AsyncMock, send_email: AsyncMock
) -> None:
    stored.return_value = None

    with pytest.raises(LookupError, match=REQUEST_ID):
        await _run()

    send_email.assert_not_awaited()
