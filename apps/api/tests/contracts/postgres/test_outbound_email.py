"""Emails on the real outbox table, sent through the real Cloudflare adapter; only Cloudflare is faked.

Each case is what a person receives: once, late, or not at all, with the row that says why.
"""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.test_account_erasure_stores import person_to_erase
from tests.helpers import present

from app.config.settings import settings
from app.constants.account_deletion import DeletionSurface
from app.constants.briefing import BriefChannel
from app.constants.email import EmailKind, EmailProviderName, EmailTopic
from app.constants.outbox import OutboxOutcome
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.email_models import EmailMessage
from app.models.notification.notification_models import NotificationStatus
from app.models.outbox_models import AccountDeletionTask, AccountDeletionWork, OutboxDocument
from app.models.user_models import UserDocument
from app.services.account_deletion import lifecycle
from app.services.account_deletion.effects import run_deletion_work
from app.services.email import send_email, send_pro_subscription_email
from app.services.email.providers import get_email_provider
from app.services.notification.channels.email import EmailChannelAdapter, PlainEmail
from app.services.notification.opt_out import stop_email
from app.services.notification.unsubscribe import build_unsubscribe_url
from app.services.outbox.drain import drain_outbox
from app.utils.auth_utils import build_user_context
from shared.py.ids import new_object_id

SEND_URL = "https://api.cloudflare.com/client/v4/accounts/account-1/email/sending/send"
ACCEPTED = httpx.Response(200, json={"errors": [], "result": {"message_id": "<1@heygaia.io>"}})
THROTTLED = httpx.Response(
    429, json={"errors": [{"code": 10004, "message": "throttled"}], "result": None}
)

pytestmark = pytest.mark.usefixtures("fake_redis")


@pytest.fixture
async def cloudflare(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[respx.Route]:
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", EmailProviderName.CLOUDFLARE)
    monkeypatch.setattr(settings, "CLOUDFLARE_EMAIL_ACCOUNT_ID", "account-1")
    monkeypatch.setattr(settings, "CLOUDFLARE_EMAIL_API_TOKEN", "cf-token")
    monkeypatch.setattr(
        type(settings), "deployment", replace(settings.deployment, emails_anyone=True)
    )
    monkeypatch.setattr(settings, "EMAIL_UNSUBSCRIBE_SECRET", "unit-test-secret")
    # The marketing list is Resend's whoever sends, and its SDK is not behind respx.
    monkeypatch.setattr(settings, "RESEND_AUDIENCE_ID", None)
    get_email_provider.cache_clear()
    with respx.mock:
        yield respx.post(SEND_URL).mock(return_value=ACCEPTED)
    get_email_provider.cache_clear()


def _email(key: str = "nurture-email:1:first_win") -> EmailMessage:
    return EmailMessage(
        sender="GAIA <brief@heygaia.io>",
        to=["reader@example.com"],
        subject="Hello",
        html="<p>hi</p>",
        idempotency_key=key,
    )


async def _statuses(engine: AsyncEngine) -> list[str]:
    async with engine.connect() as connection:
        rows = await connection.execute(text("SELECT status FROM outbox ORDER BY seq"))
        return [row.status for row in rows]


async def _wait_out_the_backoff(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE outbox SET run_after = now() WHERE status = 'pending'")
        )


async def test_an_email_asked_for_twice_is_sent_once(
    pg_engine: AsyncEngine, cloudflare: respx.Route
) -> None:
    await asyncio.gather(
        *(send_email(_email(), kind=EmailKind.SUPPORT, user_id=None) for _ in range(5))
    )
    await drain_outbox()
    await send_email(_email(), kind=EmailKind.SUPPORT, user_id=None)
    await drain_outbox()

    assert cloudflare.call_count == 1
    assert await _statuses(pg_engine) == ["done"]


async def test_an_email_for_a_change_that_rolled_back_is_never_sent(
    pg_engine: AsyncEngine, cloudflare: respx.Route
) -> None:
    @unit_of_work
    async def change() -> None:
        await send_email(_email(), kind=EmailKind.SUPPORT, user_id=None)
        raise LookupError("the change failed")

    with pytest.raises(LookupError):
        await change()
    await drain_outbox()

    assert cloudflare.call_count == 0
    assert await _statuses(pg_engine) == []


async def test_a_daily_limit_delays_an_email_instead_of_losing_it(
    pg_engine: AsyncEngine, cloudflare: respx.Route
) -> None:
    cloudflare.side_effect = [THROTTLED, THROTTLED, ACCEPTED]
    await send_email(_email(), kind=EmailKind.SUPPORT, user_id=None)

    outcomes: Counter[OutboxOutcome] = Counter()
    for _ in range(4):
        outcomes += await drain_outbox()
        await _wait_out_the_backoff(pg_engine)

    assert outcomes == {OutboxOutcome.RETRIED: 2, OutboxOutcome.DONE: 1}
    assert cloudflare.call_count == 3


async def test_a_drainer_killed_mid_send_never_mails_twice_and_leaves_a_failed_row(
    pg_engine: AsyncEngine, cloudflare: respx.Route
) -> None:
    def killed(_request: httpx.Request) -> httpx.Response:
        raise asyncio.CancelledError

    cloudflare.side_effect = killed
    await send_email(_email(), kind=EmailKind.SUPPORT, user_id=None)
    with pytest.raises(asyncio.CancelledError):
        await drain_outbox()
    assert await _statuses(pg_engine) == ["pending"]
    cloudflare.side_effect = None

    await _wait_out_the_backoff(pg_engine)
    assert await drain_outbox() == {OutboxOutcome.FAILED: 1}

    # respx counts only requests that were answered, so the killed one is not among these.
    assert cloudflare.call_count == 0
    assert await _statuses(pg_engine) == ["failed"]


async def test_a_deleted_account_takes_its_unsent_email_with_it(
    pg_engine: AsyncEngine, cloudflare: respx.Route, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())
    await send_email(_email(), kind=EmailKind.SUPPORT, user_id=user_id)
    async with pg_engine.begin() as connection:
        await connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})

    await drain_outbox()

    assert cloudflare.call_count == 0
    assert await _statuses(pg_engine) == []


async def test_after_unsubscribing_from_tips_only_the_other_emails_arrive(
    cloudflare: respx.Route, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())

    async def owe(kind: EmailKind, topic: EmailTopic) -> bool:
        message = _email(key=new_object_id())
        link = build_unsubscribe_url(user_id, topic)
        return await send_email(
            message.model_copy(update={"html": link}), kind=kind, user_id=user_id
        )

    assert await owe(EmailKind.BADGE, EmailTopic.TIPS) is True
    await stop_email(user_id, EmailTopic.TIPS)
    assert await owe(EmailKind.WIN_BACK, EmailTopic.TIPS) is False
    assert await owe(EmailKind.NOTIFICATION, EmailTopic.UPDATES) is True
    await stop_email(user_id, None)
    assert await owe(EmailKind.NOTIFICATION, EmailTopic.UPDATES) is False
    await drain_outbox()

    assert cloudflare.call_count == 2


async def test_unsubscribing_from_briefs_takes_email_off_the_schedule_and_keeps_the_briefs(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())

    await stop_email(user_id, EmailTopic.BRIEFS)

    schedule = (await briefing_state_repository.state_for(user_id)).schedule
    assert (schedule.daily.enabled, schedule.daily.channels) == (True, [BriefChannel.CHAT])
    assert (schedule.weekly.enabled, schedule.weekly.channels) == (True, [])


DELETION_SUBJECT = "Your GAIA account will be deleted"


async def _lock(user: UserDocument) -> None:
    """Have the person ask for their account to be deleted."""
    holder = build_user_context(present(await user_repository.get(user.id)), auth_provider="workos")
    with patch.object(lifecycle, "is_enabled", AsyncMock(return_value=True)):
        await lifecycle.request_deletion(holder, DeletionSurface.WEB)


async def _drain_all(engine: AsyncEngine) -> None:
    """Run the outbox until nothing is owed, each retry's wait passed at once."""
    await _wait_out_the_backoff(engine)
    while await drain_outbox():
        await _wait_out_the_backoff(engine)


def _subjects(cloudflare: respx.Route) -> list[str]:
    """Return the subject of every email Cloudflare accepted; one it throttled was not sent."""
    return [
        json.loads(call.request.content)["subject"]
        for call in cloudflare.calls
        if call.response.status_code == ACCEPTED.status_code
    ]


async def test_a_locked_account_gets_only_the_deletions_own_email_and_gets_it_once(
    pg_engine: AsyncEngine, cloudflare: respx.Route
) -> None:
    user = await person_to_erase(pg_engine, subscribed=False)
    cloudflare.side_effect = [THROTTLED]
    await send_email(_email("still-retrying"), kind=EmailKind.SUPPORT, user_id=user.id)
    assert await drain_outbox() == {OutboxOutcome.RETRIED: 1}
    cloudflare.side_effect = None
    await send_email(_email("owed-just-before"), kind=EmailKind.SUPPORT, user_id=user.id)

    await _lock(user)
    await send_email(_email("owed-while-locked"), kind=EmailKind.SUPPORT, user_id=user.id)
    await _drain_all(pg_engine)

    assert _subjects(cloudflare) == [DELETION_SUBJECT]
    # The task runs again after a drainer dies before recording it.
    waiting = present(await account_deletion_repository.get(user.id))
    await run_deletion_work(
        AccountDeletionWork(
            user_id=user.id,
            requested_at=waiting.requested_at,
            task=AccountDeletionTask.TELL_OWNER,
        )
    )
    await _drain_all(pg_engine)
    assert _subjects(cloudflare) == [DELETION_SUBJECT]
    assert set(await _statuses(pg_engine)) == {"done"}


async def test_an_email_already_picked_up_when_the_account_is_locked_is_not_sent(
    pg_engine: AsyncEngine, cloudflare: respx.Route
) -> None:
    user = await person_to_erase(pg_engine, subscribed=False)
    await send_email(_email(), kind=EmailKind.SUPPORT, user_id=user.id)
    claim = outbox_repository.claim_due

    async def claimed_then_locked(limit: int, lease: timedelta) -> list[OutboxDocument]:
        rows = await claim(limit, lease)
        await _lock(user)
        return rows

    with patch.object(outbox_repository, "claim_due", claimed_then_locked):
        assert await drain_outbox() == {OutboxOutcome.DONE: 1}

    assert cloudflare.call_count == 0


async def test_a_restored_person_hears_no_more_of_the_deletion_and_gets_their_usual_email(
    pg_engine: AsyncEngine, cloudflare: respx.Route, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "EMAIL_UNSUBSCRIBE_SECRET", "s" * 32)
    monkeypatch.setattr(settings, "RESEND_AUDIENCE_ID", "aud")
    monkeypatch.setattr(settings, "RESEND_API_KEY", "resend")
    user = await person_to_erase(pg_engine, subscribed=False)
    cloudflare.side_effect = [THROTTLED]
    with patch("app.services.email.providers.resend_provider.resend.Contacts") as contacts:
        await _lock(user)
        await drain_outbox()
        assert await drain_outbox() == {OutboxOutcome.RETRIED: 1}
        cloudflare.side_effect = None
        await lifecycle.restore_account(user.id)

        await send_pro_subscription_email(
            "Gone", user.email, user_id=user.id, idempotency_key="receipt"
        )
        reminded = await EmailChannelAdapter({}).deliver(
            PlainEmail(title="Reminder: call Mira", body="At 5pm", kind=EmailKind.NOTIFICATION),
            user.id,
        )
        await _drain_all(pg_engine)

    assert reminded.status is NotificationStatus.DELIVERED
    assert sorted(_subjects(cloudflare)) == ["Reminder: call Mira", "Welcome to GAIA Pro! 🚀"]
    # Off the marketing list since the lock, and only that: a restore does not undo an opt-out.
    contacts.remove.assert_called_once_with(audience_id="aud", email=user.email)
    contacts.create.assert_not_called()
