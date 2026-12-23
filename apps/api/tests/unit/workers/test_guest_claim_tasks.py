"""The emails to a guest who paid but has no account: queued once per payment, sent only while unclaimed.

Dodo, the queue and the mail provider's send are the faked seams; the link, the template and
the retry policy are real.
"""

from collections.abc import Iterator
from datetime import timedelta
from html import unescape
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

from arq import Retry
from arq.worker import Function
from itsdangerous import URLSafeSerializer
import pytest

from app.config.settings import settings
from app.constants.email import (
    GUEST_CLAIM_EMAIL_MAX_TRIES,
    GUEST_CLAIM_EMAIL_RETRY_DELAY,
    GUEST_CLAIM_EMAIL_TASK,
)
from app.services.email.models import EmailMessage
from app.services.payments.guest_claim_link import (
    build_guest_claim_url,
    enqueue_guest_claim_emails,
    payment_id_from_claim_token,
)
from app.services.payments.payment_service import payment_service
from app.utils.errors import AppError
from app.utils.redis_utils import RedisPoolManager
from app.worker import TASK_FUNCTIONS
from app.workers.task_envelope import ArqJobContext
from app.workers.tasks.guest_claim_tasks import send_guest_claim_email

PAYMENT_ID = "pay_1"
SUBSCRIPTION_ID = "sub_guest"


@pytest.fixture(autouse=True)
def link_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "EMAIL_UNSUBSCRIBE_SECRET", "test-link-secret")


@pytest.fixture
def remote() -> Iterator[SimpleNamespace]:
    """Serve the guest's subscription as Dodo has it: paid, active, nobody's."""
    subscription = SimpleNamespace(
        status="active",
        metadata={"guest_claim_hash": "abc"},
        customer=SimpleNamespace(name="Payer", email="payer@example.com"),
    )

    async def _retrieve(subscription_id: str) -> SimpleNamespace:
        assert subscription_id == SUBSCRIPTION_ID
        return subscription

    with patch.object(payment_service, "retrieve_subscription", _retrieve):
        yield subscription


@pytest.fixture
def provider() -> Iterator[AsyncMock]:
    with patch("app.services.email.senders.send_email", new_callable=AsyncMock) as send:
        yield send


@pytest.mark.unit
class TestGuestClaimEmail:
    async def test_the_payer_gets_a_link_that_claims_their_payment(
        self, remote: SimpleNamespace, provider: AsyncMock
    ) -> None:
        result = await send_guest_claim_email({}, PAYMENT_ID, SUBSCRIPTION_ID, 2)

        [(message,)] = [c.args for c in provider.await_args_list]
        assert isinstance(message, EmailMessage)
        assert message.to == ["payer@example.com"]
        assert message.subject == "Your GAIA Pro is ready, just create your account"
        assert message.idempotency_key == f"guest-claim-email:{PAYMENT_ID}:2"
        assert "Hey Payer," in message.html
        [link] = re.findall(r'href="([^"]*claim=[^"]*)"', message.html)
        url = urlsplit(unescape(link))
        assert url.path == "/welcome"
        assert payment_id_from_claim_token(parse_qs(url.query)["claim"][0]) == PAYMENT_ID
        assert result == f"sent {PAYMENT_ID}"

    @pytest.mark.parametrize(
        ("change", "reason"),
        [
            ({"metadata": {"guest_claim_hash": "abc", "user_id": "u1"}}, "skipped: claimed"),
            ({"status": "cancelled"}, "skipped: cancelled"),
        ],
    )
    async def test_someone_who_claimed_or_cancelled_is_left_alone(
        self, remote: SimpleNamespace, provider: AsyncMock, change: dict[str, object], reason: str
    ) -> None:
        vars(remote).update(change)

        assert await send_guest_claim_email({}, PAYMENT_ID, SUBSCRIPTION_ID, 1) == reason
        provider.assert_not_awaited()

    @pytest.mark.parametrize(("job", "factor"), [({}, 1), ({"job_try": 1}, 1), ({"job_try": 3}, 4)])
    async def test_a_provider_failure_defers_a_retry_that_backs_off(
        self, remote: SimpleNamespace, provider: AsyncMock, job: ArqJobContext, factor: int
    ) -> None:
        provider.side_effect = RuntimeError("mail provider down")

        with pytest.raises(Retry) as retry:
            await send_guest_claim_email(job, PAYMENT_ID, SUBSCRIPTION_ID, 1)

        expected = (GUEST_CLAIM_EMAIL_RETRY_DELAY * factor).total_seconds() * 1000
        assert retry.value.defer_score == pytest.approx(expected)


@pytest.mark.unit
class TestGuestClaimLink:
    async def test_a_payment_queues_an_email_and_two_reminders_once_each(self) -> None:
        pool = AsyncMock()

        with patch.object(RedisPoolManager, "get_pool", AsyncMock(return_value=pool)):
            await enqueue_guest_claim_emails(PAYMENT_ID, SUBSCRIPTION_ID)

        jobs = [
            (c.args, c.kwargs["_job_id"], c.kwargs["_defer_by"])
            for c in pool.enqueue_job.await_args_list
        ]
        assert jobs == [
            (
                (GUEST_CLAIM_EMAIL_TASK, PAYMENT_ID, SUBSCRIPTION_ID, attempt),
                f"guestclaim:{PAYMENT_ID}:{attempt}",
                delay,
            )
            for attempt, delay in [
                (1, timedelta(minutes=10)),
                (2, timedelta(days=1)),
                (3, timedelta(days=3)),
            ]
        ]

    def test_the_job_is_registered_under_the_name_it_is_queued_by(self) -> None:
        [job] = [
            task
            for task in TASK_FUNCTIONS
            if isinstance(task, Function) and task.name == GUEST_CLAIM_EMAIL_TASK
        ]

        assert job.max_tries == GUEST_CLAIM_EMAIL_MAX_TRIES

    def test_no_signing_secret_fails_loud(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "EMAIL_UNSUBSCRIBE_SECRET", None)

        with pytest.raises(AppError) as refused:
            build_guest_claim_url(PAYMENT_ID)

        assert refused.value.status_code == 503
        assert refused.value.message == "Emailed checkout links are not configured."
        assert (refused.value.why, refused.value.fix) == (
            "The email link signing secret (EMAIL_UNSUBSCRIBE_SECRET) is missing.",
            "Set EMAIL_UNSUBSCRIBE_SECRET and retry.",
        )

    def test_only_a_token_signed_for_claiming_claims(self) -> None:
        """The salt is pinned: changing it would break every link already emailed."""
        claiming = URLSafeSerializer("test-link-secret", salt="guest-checkout-claim")
        another_link = URLSafeSerializer("test-link-secret", salt="unsubscribe")

        assert payment_id_from_claim_token(str(claiming.dumps(PAYMENT_ID))) == PAYMENT_ID
        assert payment_id_from_claim_token(str(another_link.dumps(PAYMENT_ID))) is None
