"""The rest of the user's inbox in groups: sorted by a scripted model from two connected mailboxes, kept on real rows."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from email.utils import format_datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import ME

from app.constants.integrations import GMAIL_INTEGRATION_ID, IntegrationStatus
from app.constants.mail_groups import MailGroup
from app.db.repositories.user_integrations import UserIntegrationsRepository
from app.models.composio_schemas.gmail import GmailMessageView
from app.models.integration_models import IntegrationAccount
from app.models.sorted_mail_models import MailPlace, MailPlaces
from app.services.mail import sorting
from app.services.mail.inbox_view import mail_in_groups
from app.services.mail.sorting import sort_new_mail

WORK, HOME = "acc_work", "acc_home"
INBOXES = {WORK: "Invoice 14", HOME: "Dinner on Friday"}
PLACES = {"Invoice 14": MailGroup.RECEIPTS, "Dinner on Friday": MailGroup.PEOPLE}


def _mail(account: str) -> GmailMessageView:
    return GmailMessageView(
        id=f"m_{account}",
        thread_id=f"t_{account}",
        sender="Priya <priya@acme.com>",
        from_address="priya@acme.com",
        to="me@acme.com",
        subject=INBOXES[account],
        snippet="",
        time=format_datetime(datetime.now(UTC)),
        is_read=False,
        attachments=[],
        labels=["INBOX"],
        cc="",
        bcc="",
    )


async def _find(_user_id: str, account: str, _query: str, *, limit: int) -> list[str]:
    return [f"m_{account}"][:limit]


async def _read(
    _user_id: str, account: str, ids: Sequence[str], _format: str
) -> list[GmailMessageView]:
    return [_mail(account) for _ in ids]


async def _place(_user_id: str, prompt: str, _call: object) -> MailPlaces:
    asked = sorted(PLACES, key=prompt.index)
    return MailPlaces(
        mails=[
            MailPlace(n=n, group=PLACES[subject], question="")
            for n, subject in enumerate(asked, start=1)
        ]
    )


async def _connect(*accounts: str) -> None:
    await UserIntegrationsRepository().save_accounts(
        ME,
        GMAIL_INTEGRATION_ID,
        accounts=[
            IntegrationAccount(id=each, connected_account_id=each, label=each) for each in accounts
        ],
        primary_account_id=accounts[0],
        status=IntegrationStatus.CONNECTED,
    )


async def _shown() -> dict[MailGroup, list[str]]:
    return {each.group: [mail.subject for mail in each.mails] for each in await mail_in_groups(ME)}


@pytest.fixture(autouse=True)
async def _inboxes(
    pg_engine: AsyncEngine, make_user: MakeUser, make_integration: MakeIntegration
) -> AsyncIterator[None]:
    await make_user(ME)
    await make_integration(GMAIL_INTEGRATION_ID)
    await _connect(WORK, HOME)
    with (
        patch.object(sorting, "find_messages", _find),
        patch.object(sorting, "read_messages", _read),
        patch.object(sorting, "user_profile", AsyncMock(return_value="")),
        patch.object(sorting, "checked_structured_call", _place),
    ):
        yield


async def test_new_mail_of_every_mailbox_is_put_in_its_group_once() -> None:
    assert await sort_new_mail(ME) == 2
    assert await _shown() == {
        MailGroup.PEOPLE: ["Dinner on Friday"],
        MailGroup.RECEIPTS: ["Invoice 14"],
    }
    assert await sort_new_mail(ME) == 0


async def test_a_mailbox_that_is_disconnected_takes_its_mail_with_it() -> None:
    """Regression: its mail stood on the page for two weeks after the user took their mailbox away."""
    await sort_new_mail(ME)
    await _connect(HOME)

    assert await _shown() == {MailGroup.PEOPLE: ["Dinner on Friday"]}
