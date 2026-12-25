"""The Cloudflare email adapter, against the answers Cloudflare's API really gave (recorded 2026-12-25)."""

import asyncio
from collections.abc import Iterator
import json
from unittest.mock import AsyncMock, patch

import fakeredis.aioredis
import httpx
import pytest
import respx

from app.agents.tools.execute.effect_claims import EffectKeyReused, StoredEffect, call_digest
from app.config.settings import settings
from app.constants.email import EmailProviderName
from app.models.email_models import EmailMessage
from app.services.email import forget_recipient, remove_marketing_contact
from app.services.email.providers import get_email_provider, get_marketing_contacts
from app.services.email.providers.base import EmailProvider
from app.services.email.providers.cloudflare_provider import CloudflareEmailProvider
from app.services.email.providers.resend_provider import ResendEmailProvider
from app.services.outbox.errors import EffectGivenUpError
from tests.helpers import captured_wide_event

SENDING_URL = "https://api.cloudflare.com/client/v4/accounts/account-1/email/sending"
SEND_URL = f"{SENDING_URL}/send"
SUPPRESSIONS_URL = f"{SENDING_URL}/suppressions"
MESSAGE_ID = "<OysnoAbm8exuag7l9N55facdiwzsgXa4doFI@heygaia.io>"
MESSAGE = EmailMessage(
    sender="Aryan from GAIA <aryan@heygaia.io>",
    to=["reader@example.com"],
    subject="Hello",
    html="<p>hi</p>",
    reply_to="support@heygaia.io",
    headers={"List-Unsubscribe": "<https://api.heygaia.io/u>"},
    idempotency_key="welcome-email:1",
)

pytestmark = pytest.mark.usefixtures("fake_redis", "configured_account")


def _accepted(**fields: list[str]) -> httpx.Response:
    result = {
        "message_id": MESSAGE_ID,
        "delivered": [],
        "queued": MESSAGE.to,
        "permanent_bounces": [],
        "suppressed_recipients": [],
    }
    body = {"success": True, "errors": [], "messages": [], "result": result | fields}
    return httpx.Response(200, json=body)


def _refused(status: int, code: int, reason: str) -> httpx.Response:
    errors = [{"code": code, "message": reason}]
    return httpx.Response(
        status, json={"success": False, "errors": errors, "messages": [], "result": None}
    )


THROTTLED = _refused(429, 10004, "email.sending.error.throttled")


@pytest.fixture
def configured_account(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CLOUDFLARE_EMAIL_ACCOUNT_ID", "account-1")
    monkeypatch.setattr(settings, "CLOUDFLARE_EMAIL_API_TOKEN", "cf-token")


@pytest.fixture
def cloudflare() -> Iterator[respx.Route]:
    with respx.mock:
        yield respx.post(SEND_URL).mock(return_value=_accepted())


async def test_the_email_reaches_cloudflare_in_the_shape_its_api_takes(
    cloudflare: respx.Route,
) -> None:
    async with captured_wide_event() as event:
        await CloudflareEmailProvider().send(MESSAGE)

    request = cloudflare.calls.last.request
    assert (b"Authorization", b"Bearer cf-token") in request.headers.raw
    assert set(request.extensions["timeout"].values()) == {30.0}
    assert json.loads(request.content) == {
        "from": {"address": "aryan@heygaia.io", "name": "Aryan from GAIA"},
        "to": ["reader@example.com"],
        "subject": "Hello",
        "html": "<p>hi</p>",
        "reply_to": "support@heygaia.io",
        "headers": {"List-Unsubscribe": "<https://api.heygaia.io/u>"},
    }
    assert event["cloudflare_message_id"] == MESSAGE_ID


async def test_a_plain_email_carries_no_empty_fields(cloudflare: respx.Route) -> None:
    plain = EmailMessage(sender="brief@heygaia.io", to=["a@example.com"], subject="s", html="h")

    await CloudflareEmailProvider().send(plain)

    assert json.loads(cloudflare.calls.last.request.content) == {
        "from": "brief@heygaia.io",
        "to": ["a@example.com"],
        "subject": "s",
        "html": "h",
    }


async def test_an_email_already_sent_is_not_sent_again(cloudflare: respx.Route) -> None:
    assert [await CloudflareEmailProvider().send(MESSAGE) for _ in range(3)] == [True, True, True]

    assert cloudflare.call_count == 1


async def test_a_sent_email_is_remembered_with_the_id_cloudflare_gave_it(
    cloudflare: respx.Route, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    await CloudflareEmailProvider().send(MESSAGE)

    claim = await fake_redis.get("execute:effect:cloudflare_email:welcome-email:1")
    remembered = StoredEffect.model_validate_json(claim)
    assert remembered.output == MESSAGE_ID
    assert remembered.call_digest == call_digest("cloudflare_email", MESSAGE.model_dump(), None)


async def test_a_key_reused_for_another_email_is_refused_and_forgets_nothing(
    cloudflare: respx.Route,
) -> None:
    await CloudflareEmailProvider().send(MESSAGE)
    for _ in range(2):
        with pytest.raises(EffectKeyReused):
            await CloudflareEmailProvider().send(MESSAGE.model_copy(update={"subject": "Other"}))

    await CloudflareEmailProvider().send(MESSAGE)
    assert cloudflare.call_count == 1


async def test_another_email_is_not_mistaken_for_it(cloudflare: respx.Route) -> None:
    await CloudflareEmailProvider().send(MESSAGE)
    await CloudflareEmailProvider().send(MESSAGE.model_copy(update={"idempotency_key": "other"}))

    assert cloudflare.call_count == 2


@pytest.mark.parametrize(
    "first",
    [
        THROTTLED,
        _refused(401, 10000, "Authentication error"),
        _refused(403, 10207, "email.sending.error.email.account_suspended"),
        _refused(409, 10206, "email.sending.error.email.sending_not_ready"),
        _refused(500, 10002, "email.sending.error.internal_server"),
        httpx.ConnectError("no route"),
        httpx.ConnectTimeout("slow"),
    ],
    ids=["limit", "token", "suspended", "setup", "internal", "unreachable", "connect timeout"],
)
async def test_an_email_cloudflare_did_not_take_is_sent_on_the_next_try(
    cloudflare: respx.Route, first: httpx.Response | httpx.TransportError
) -> None:
    cloudflare.side_effect = [first, _accepted()]

    with pytest.raises(Exception) as failure:
        await CloudflareEmailProvider().send(MESSAGE)
    assert not isinstance(failure.value, EffectGivenUpError)

    await CloudflareEmailProvider().send(MESSAGE)
    assert cloudflare.call_count == 2


async def test_a_refusal_says_all_that_cloudflare_said(cloudflare: respx.Route) -> None:
    errors = [{"code": 10004, "message": "throttled"}, {"code": 10002, "message": "internal"}]
    cloudflare.mock(return_value=httpx.Response(429, json={"errors": errors, "result": None}))

    with pytest.raises(RuntimeError) as failure:
        await CloudflareEmailProvider().send(MESSAGE)

    assert str(failure.value) == (
        "Cloudflare refused the email (429): 10004 throttled, 10002 internal"
    )


async def test_an_email_that_is_itself_wrong_is_given_up_on(cloudflare: respx.Route) -> None:
    cloudflare.mock(return_value=_refused(400, 10202, "email.sending.error.email.invalid"))

    with pytest.raises(EffectGivenUpError, match="10202 email.sending.error.email.invalid"):
        await CloudflareEmailProvider().send(MESSAGE)


@pytest.mark.parametrize(
    "lost",
    [
        httpx.ReadTimeout("no answer"),
        httpx.RemoteProtocolError("closed"),
        httpx.Response(502, text="<html>Bad gateway</html>"),
    ],
    ids=["no answer", "cut off", "not cloudflare's answer"],
)
async def test_an_email_that_may_have_gone_out_is_not_sent_again_by_itself(
    cloudflare: respx.Route, lost: httpx.Response | httpx.TransportError
) -> None:
    cloudflare.side_effect = [lost, _accepted()]

    with pytest.raises(EffectGivenUpError) as given_up:
        await CloudflareEmailProvider().send(MESSAGE)

    assert str(given_up.value) == (
        "no answer from Cloudflare, so the email may have gone out; "
        "look for it in the Email Sending activity log before sending it again"
    )
    assert cloudflare.call_count == 1


async def test_a_worker_killed_mid_send_leaves_an_email_nobody_resends(
    cloudflare: respx.Route,
) -> None:
    """The claim outlives the process: a cancellation skips the same cleanup a kill does."""

    def killed(_request: httpx.Request) -> httpx.Response:
        raise asyncio.CancelledError

    cloudflare.side_effect = killed
    with pytest.raises(asyncio.CancelledError):
        await CloudflareEmailProvider().send(MESSAGE)
    cloudflare.side_effect = None

    # respx counts only requests that were answered, so the killed one is not among these.
    with pytest.raises(EffectGivenUpError, match="may have gone out"):
        await CloudflareEmailProvider().send(MESSAGE)
    assert cloudflare.call_count == 0

    # Given up on once, so a person who has checked can run it again.
    await CloudflareEmailProvider().send(MESSAGE)
    assert cloudflare.call_count == 1


async def test_a_suppressed_recipient_is_left_alone_without_an_error(
    cloudflare: respx.Route,
) -> None:
    suppressed = "email.sending.error.email.recipient_suppressed"
    cloudflare.mock(return_value=_refused(400, 10205, suppressed))

    async with captured_wide_event() as event:
        taken = [await CloudflareEmailProvider().send(MESSAGE) for _ in range(2)]

    assert taken == [False, False]
    assert cloudflare.call_count == 1
    assert [warning["msg"] for warning in event["warnings"]] == ["email.recipient_suppressed"]


@pytest.mark.parametrize(
    ("field", "taken"), [("permanent_bounces", True), ("suppressed_recipients", False)]
)
async def test_a_recipient_that_bounced_at_once_was_sent_to_and_a_suppressed_one_was_not(
    cloudflare: respx.Route, field: str, taken: bool
) -> None:
    cloudflare.mock(return_value=_accepted(**{field: MESSAGE.to}))

    async with captured_wide_event() as event:
        assert await CloudflareEmailProvider().send(MESSAGE) is taken

    assert [warning["msg"] for warning in event["warnings"]] == ["email.recipient_unreachable"]


async def test_nothing_is_sent_while_the_claim_cannot_be_kept(
    cloudflare: respx.Route,
    fake_redis: fakeredis.aioredis.FakeRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def down(*_args: object, **_kwargs: object) -> None:
        raise ConnectionError("redis is down")

    monkeypatch.setattr(fake_redis, "set", down)

    with pytest.raises(ConnectionError):
        await CloudflareEmailProvider().send(MESSAGE)

    assert cloudflare.call_count == 0


@pytest.mark.parametrize("missing", ["CLOUDFLARE_EMAIL_ACCOUNT_ID", "CLOUDFLARE_EMAIL_API_TOKEN"])
async def test_it_is_not_ready_without_both_settings(
    missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert await CloudflareEmailProvider().is_configured() is True
    monkeypatch.setattr(settings, missing, None)
    assert await CloudflareEmailProvider().is_configured() is False
    with pytest.raises(RuntimeError, match=f"^{missing} is not set$"):
        await CloudflareEmailProvider().send(MESSAGE)


@pytest.mark.parametrize(
    ("name", "adapter"),
    [
        (EmailProviderName.RESEND, ResendEmailProvider),
        (EmailProviderName.CLOUDFLARE, CloudflareEmailProvider),
    ],
)
def test_the_setting_picks_the_sender_and_the_audience_stays_with_resend(
    name: EmailProviderName, adapter: type[EmailProvider], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", name)
    monkeypatch.setattr(settings, "RESEND_AUDIENCE_ID", "audience")
    get_email_provider.cache_clear()
    try:
        assert isinstance(get_email_provider(), adapter)
        assert isinstance(get_marketing_contacts(), ResendEmailProvider)
    finally:
        get_email_provider.cache_clear()


def test_a_deployment_without_an_audience_has_no_contacts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "RESEND_AUDIENCE_ID", None)
    assert get_marketing_contacts() is None


@pytest.fixture
def sends_with_cloudflare(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", EmailProviderName.CLOUDFLARE)
    get_email_provider.cache_clear()
    yield
    get_email_provider.cache_clear()


@pytest.mark.usefixtures("sends_with_cloudflare")
@pytest.mark.parametrize(("audience", "removed"), [("aud", 1), (None, 0)])
async def test_an_erased_person_leaves_resends_audience_though_cloudflare_sends(
    audience: str | None, removed: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "RESEND_AUDIENCE_ID", audience)
    module = "app.services.email.providers.resend_provider"
    with (
        patch.object(ResendEmailProvider, "_apply_api_key", AsyncMock()),
        patch(f"{module}.resend.Contacts.remove") as remove,
    ):
        await remove_marketing_contact("reader@example.com")

    assert [call.kwargs for call in remove.call_args_list] == [
        {"audience_id": "aud", "email": "reader@example.com"}
    ] * removed


def _blocked(*ids: str, read_only: str = "", cursor: str | None = None) -> httpx.Response:
    entries = [{"id": i, "email": MESSAGE.to[0], "read_only": i == read_only} for i in ids]
    return httpx.Response(200, json={"result": entries, "result_info": {"next_cursor": cursor}})


async def test_forgetting_a_person_drops_their_claims_and_every_entry_blocking_them(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    claims = "execute:effect:cloudflare_email:"
    await fake_redis.mset({f"{claims}{key}": "1" for key in ("theirs", "theirs-too", "another")})
    with respx.MockRouter() as router:
        listed = router.get(SUPPRESSIONS_URL).mock(
            side_effect=[_blocked("s1", cursor="more"), _blocked("s2")]
        )
        deleted = router.delete(url__startswith=f"{SUPPRESSIONS_URL}/").mock(
            side_effect=[httpx.Response(200), httpx.Response(404)]
        )
        await CloudflareEmailProvider().forget(MESSAGE.to[0], ["theirs", "theirs-too"])

        assert [dict(call.request.url.params) for call in listed.calls] == [
            {"email": MESSAGE.to[0]},
            {"email": MESSAGE.to[0], "cursor": "more"},
        ]
        assert [call.request.url.path.rpartition("/")[2] for call in deleted.calls] == ["s1", "s2"]
        assert deleted.calls.last.request.headers["Authorization"] == "Bearer cf-token"
    assert await fake_redis.keys("*") == [f"{claims}another"]


async def test_an_entry_cloudflare_lets_nobody_delete_does_not_stop_an_erasure() -> None:
    with respx.MockRouter() as router:
        router.get(SUPPRESSIONS_URL).mock(return_value=_blocked("s1", "s2", read_only="s1"))
        other = router.delete(f"{SUPPRESSIONS_URL}/s2").respond(200)
        async with captured_wide_event() as event:
            await CloudflareEmailProvider().forget(MESSAGE.to[0], [])

        assert other.called
    assert event["warnings"] == [{"msg": "email.suppression_read_only", "suppression_id": "s1"}]


@pytest.mark.parametrize(("listing", "deleting"), [(500, 200), (200, 403)])
async def test_an_entry_that_stays_fails_the_erasure(listing: int, deleting: int) -> None:
    found = _blocked("s1") if listing == 200 else httpx.Response(listing)
    with respx.MockRouter(assert_all_called=False) as router:
        router.get(SUPPRESSIONS_URL).mock(return_value=found)
        router.delete(f"{SUPPRESSIONS_URL}/s1").respond(deleting)
        with pytest.raises(httpx.HTTPStatusError):
            await CloudflareEmailProvider().forget(MESSAGE.to[0], [])


@pytest.mark.parametrize("ready", [ResendEmailProvider, CloudflareEmailProvider])
async def test_every_provider_set_up_forgets_whichever_one_sends(
    ready: type[EmailProvider],
) -> None:
    """One that sent before EMAIL_PROVIDER changed still keeps addresses."""
    asked: dict[type[EmailProvider], AsyncMock] = {}
    with (
        patch.object(ResendEmailProvider, "forget") as asked[ResendEmailProvider],
        patch.object(CloudflareEmailProvider, "forget") as asked[CloudflareEmailProvider],
        patch.object(
            ResendEmailProvider,
            "is_configured",
            AsyncMock(return_value=ready is ResendEmailProvider),
        ),
        patch.object(
            CloudflareEmailProvider,
            "is_configured",
            AsyncMock(return_value=ready is CloudflareEmailProvider),
        ),
    ):
        await forget_recipient("reader@example.com", ["k"])

    for adapter, forget in asked.items():
        assert forget.await_count == (adapter is ready), adapter
    asked[ready].assert_awaited_once_with("reader@example.com", ["k"])
