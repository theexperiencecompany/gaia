"""Emails on the real outbox table, sent through the real Cloudflare adapter; only Cloudflare is faked.

Each case is what a person receives: once, late, or not at all, with the row that says why.
"""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator

import httpx
import pytest
import respx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.config.settings import settings
from app.constants.email import EmailProviderName
from app.constants.outbox import OutboxOutcome
from app.db.unit_of_work import unit_of_work
from app.models.email_models import EmailMessage
from app.services.email import send_email
from app.services.email.providers import get_email_provider
from app.services.outbox.drain import drain_outbox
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
    await asyncio.gather(*(send_email(_email(), user_id=None) for _ in range(5)))
    await drain_outbox()
    await send_email(_email(), user_id=None)
    await drain_outbox()

    assert cloudflare.call_count == 1
    assert await _statuses(pg_engine) == ["done"]


async def test_an_email_for_a_change_that_rolled_back_is_never_sent(
    pg_engine: AsyncEngine, cloudflare: respx.Route
) -> None:
    @unit_of_work
    async def change() -> None:
        await send_email(_email(), user_id=None)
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
    await send_email(_email(), user_id=None)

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
    await send_email(_email(), user_id=None)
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
    await send_email(_email(), user_id=user_id)
    async with pg_engine.begin() as connection:
        await connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})

    await drain_outbox()

    assert cloudflare.call_count == 0
    assert await _statuses(pg_engine) == []
