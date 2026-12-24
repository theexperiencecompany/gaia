"""The Cloudflare email adapter, up to the HTTP request the email Worker receives."""

from collections.abc import Iterator
import json
from pathlib import Path

import httpx
import pytest
import respx

from app.config.settings import settings
from app.constants.email import EmailProviderName
from app.services.email.models import EmailMessage
from app.services.email.providers import get_email_provider, get_marketing_contacts
from app.services.email.providers.base import EmailProvider
from app.services.email.providers.cloudflare_provider import CloudflareEmailProvider
from app.services.email.providers.resend_provider import ResendEmailProvider
from shared.py import retry
from tests.helpers import captured_wide_event

WORKER_URL = "https://email-worker.test"
# The Worker's own tests post this same file, so a field renamed on one side fails on the other.
WORKER_REQUEST = (
    Path(__file__).resolve().parents[5] / "apps/email-worker/test/gaia-request.json"
).read_text()
MESSAGE = EmailMessage.model_validate_json(WORKER_REQUEST)
ACCEPTED = httpx.Response(202, json={"id": "delivery-1"})


@pytest.fixture(autouse=True)
def worker_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "EMAIL_WORKER_URL", WORKER_URL)
    monkeypatch.setattr(settings, "EMAIL_WORKER_TOKEN", "shared-token")
    monkeypatch.setattr(retry, "wait_random_exponential", lambda **_: lambda _state: 0)


@pytest.fixture
def worker() -> Iterator[respx.Route]:
    with respx.mock:
        yield respx.post(f"{WORKER_URL}/emails").mock(return_value=ACCEPTED)


def _keys(worker: respx.Route) -> list[str]:
    return [call.request.headers["Idempotency-Key"] for call in worker.calls]


def test_the_shared_request_holds_every_field_an_email_can_have() -> None:
    """The Worker refuses a field it does not know, so a new one must reach its tests through this file."""
    assert json.loads(WORKER_REQUEST).keys() == EmailMessage.model_fields.keys() - {
        "idempotency_key"
    }


async def test_the_worker_receives_the_message_its_own_tests_expect(worker: respx.Route) -> None:
    async with captured_wide_event() as event:
        await CloudflareEmailProvider().send(MESSAGE.model_copy(update={"idempotency_key": "k:1"}))

    request = worker.calls.last.request
    assert json.loads(request.content) == json.loads(WORKER_REQUEST)
    assert request.headers["Authorization"] == "Bearer shared-token"
    assert request.headers["Idempotency-Key"] == "k:1"
    assert event["email_delivery_id"] == "delivery-1"


@pytest.mark.parametrize(
    "first",
    [httpx.ConnectError("refused"), httpx.ReadTimeout("no answer"), httpx.Response(503)],
    ids=["unreachable", "answer lost", "worker down"],
)
async def test_an_email_without_a_key_is_asked_for_again_under_one_key(
    worker: respx.Route, first: httpx.Response | httpx.TransportError
) -> None:
    worker.side_effect = [first, first, ACCEPTED]

    await CloudflareEmailProvider().send(MESSAGE)

    assert len(_keys(worker)) == 3
    assert len(set(_keys(worker))) == 1


async def test_two_emails_that_read_the_same_are_two_emails(worker: respx.Route) -> None:
    for _ in range(2):
        await CloudflareEmailProvider().send(EmailMessage.model_validate_json(WORKER_REQUEST))

    assert len(set(_keys(worker))) == 2


@pytest.mark.parametrize("status", [400, 401, 422])
async def test_a_refused_request_raises_at_once(worker: respx.Route, status: int) -> None:
    worker.mock(return_value=httpx.Response(status))

    with pytest.raises(httpx.HTTPStatusError):
        await CloudflareEmailProvider().send(MESSAGE)

    assert worker.call_count == 1


async def test_a_worker_that_stays_down_is_the_callers_to_handle(worker: respx.Route) -> None:
    worker.mock(return_value=httpx.Response(500))

    with pytest.raises(httpx.HTTPStatusError):
        await CloudflareEmailProvider().send(MESSAGE)

    assert worker.call_count == retry.OWN_API.retries + 1


@pytest.mark.parametrize("missing", ["EMAIL_WORKER_URL", "EMAIL_WORKER_TOKEN"])
async def test_it_is_not_ready_without_both_settings(
    missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert await CloudflareEmailProvider().is_configured() is True
    monkeypatch.setattr(settings, missing, None)
    assert await CloudflareEmailProvider().is_configured() is False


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
