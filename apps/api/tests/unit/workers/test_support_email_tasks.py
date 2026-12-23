"""A support request's emails: one job each, read from the stored row, retried without resending.

The repository and the mail provider's send are the faked seams; the senders, the templates
and the retry policy are real.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from arq import Retry
from arq.worker import Function
import pytest

from app.constants.email import (
    SUPPORT_EMAIL_MAX_TRIES,
    SUPPORT_EMAIL_RETRY_DELAY,
    SUPPORT_TEAM_EMAIL_TASK,
    SUPPORT_USER_EMAIL_TASK,
)
from app.models.outbox_models import SupportEmails
from app.models.support_models import SupportAttachment, SupportRequestDocument, SupportRequestType
from app.services.email.models import EmailMessage
from app.services.email.support_delivery import enqueue_support_emails
from app.utils.redis_utils import RedisPoolManager
from app.worker import TASK_FUNCTIONS
from app.workers.tasks.support_email_tasks import send_support_team_email, send_support_user_email
from tests.helpers import last_await

REQUEST_ID = "5c1f9a52-0000-4000-8000-000000000001"
TICKET_ID = "GAIA-20260320-ABCD1234"
SUPPORT_EMAIL = "support@heygaia.io"
FILE_URL = "https://files.example.com/support/screenshot.png"


def _stored_request(**overrides: object) -> SupportRequestDocument:
    data: dict[str, object] = {
        "id": REQUEST_ID,
        "ticket_id": TICKET_ID,
        "user_id": "6ac74a19fa5dfaf1f5770471",
        "user_email": "user@example.com",
        "user_name": "Test User",
        "type": SupportRequestType.SUPPORT,
        "title": "Cannot log in",
        "description": "The login page keeps spinning forever.",
        "created_at": datetime(2026, 3, 20, tzinfo=UTC),
        "attachments": [
            SupportAttachment(
                filename="screenshot.png",
                file_size=3,
                content_type="image/png",
                file_url=FILE_URL,
            )
        ],
    }
    data.update(overrides)
    return SupportRequestDocument.model_validate(data)


@pytest.fixture
def stored_request():
    repo = AsyncMock()
    repo.get.return_value = _stored_request()
    with patch("app.workers.tasks.support_email_tasks.support_request_repository", repo):
        yield repo


@pytest.fixture
def provider():
    """Fake the mail provider's send, the one thing that leaves the building."""
    with patch("app.services.email.senders.send_email", new_callable=AsyncMock) as send:
        yield send


class TestTeamEmailJob:
    async def test_the_named_support_address_is_told_with_the_stored_attachment(
        self, stored_request, provider
    ):
        await send_support_team_email({}, REQUEST_ID, SUPPORT_EMAIL)

        stored_request.get.assert_awaited_once_with(REQUEST_ID)
        [(message,)] = [c.args for c in provider.await_args_list]
        assert isinstance(message, EmailMessage)
        assert message.to == [SUPPORT_EMAIL]
        assert message.reply_to == "user@example.com"
        assert message.subject.startswith(f"[{TICKET_ID}]")
        assert FILE_URL in message.html

    async def test_a_missing_request_fails_loud_and_sends_nothing(self, stored_request, provider):
        stored_request.get.return_value = None

        with pytest.raises(LookupError, match=REQUEST_ID):
            await send_support_team_email({}, REQUEST_ID, SUPPORT_EMAIL)

        provider.assert_not_awaited()

    async def test_a_provider_failure_defers_a_retry_that_backs_off(self, stored_request, provider):
        provider.side_effect = RuntimeError("mail provider down")

        with pytest.raises(Retry) as first:
            await send_support_team_email({"job_try": 1}, REQUEST_ID, SUPPORT_EMAIL)
        with pytest.raises(Retry) as third:
            await send_support_team_email({"job_try": 3}, REQUEST_ID, SUPPORT_EMAIL)

        assert first.value.defer_score == pytest.approx(
            SUPPORT_EMAIL_RETRY_DELAY.total_seconds() * 1000
        )
        assert third.value.defer_score == pytest.approx(
            (SUPPORT_EMAIL_RETRY_DELAY * 4).total_seconds() * 1000
        )

    async def test_a_retry_resends_under_the_idempotency_key_of_the_first_attempt(
        self, stored_request, provider
    ):
        provider.side_effect = [RuntimeError("timed out after the provider accepted it"), None]

        with pytest.raises(Retry):
            await send_support_team_email({"job_try": 1}, REQUEST_ID, SUPPORT_EMAIL)
        await send_support_team_email({"job_try": 2}, REQUEST_ID, SUPPORT_EMAIL)

        keys = [c.args[0].idempotency_key for c in provider.await_args_list]
        assert keys == [f"support-email:{TICKET_ID}:{SUPPORT_EMAIL}"] * 2


class TestUserEmailJob:
    async def test_the_requester_gets_the_confirmation(self, stored_request, provider):
        await send_support_user_email({}, REQUEST_ID)

        [(message,)] = [c.args for c in provider.await_args_list]
        assert message.to == ["user@example.com"]
        assert message.subject == f"[{TICKET_ID}] Your support request has been received"
        assert message.idempotency_key == f"support-email:{TICKET_ID}:user"

    async def test_a_visitor_without_a_name_is_addressed_as_user(self, stored_request, provider):
        stored_request.get.return_value = _stored_request(user_id=None, user_name=None)

        await send_support_user_email({}, REQUEST_ID)

        assert "Thanks for reaching out, User" in last_await(provider).args[0].html

    async def test_a_missing_request_fails_loud_and_sends_nothing(self, stored_request, provider):
        stored_request.get.return_value = None

        with pytest.raises(LookupError, match=REQUEST_ID):
            await send_support_user_email({}, REQUEST_ID)

        provider.assert_not_awaited()

    async def test_a_job_that_does_not_name_its_try_defers_the_first_delay(
        self, stored_request, provider
    ):
        provider.side_effect = RuntimeError("mail provider down")

        with pytest.raises(Retry) as retry:
            await send_support_user_email({}, REQUEST_ID)

        assert retry.value.defer_score == pytest.approx(
            SUPPORT_EMAIL_RETRY_DELAY.total_seconds() * 1000
        )

    async def test_a_provider_failure_defers_a_retry(self, stored_request, provider):
        provider.side_effect = RuntimeError("mail provider down")

        with pytest.raises(Retry) as retry:
            await send_support_user_email({"job_try": 2}, REQUEST_ID)

        assert retry.value.defer_score == pytest.approx(
            (SUPPORT_EMAIL_RETRY_DELAY * 2).total_seconds() * 1000
        )


class TestEnqueue:
    async def test_one_job_per_email_each_under_its_own_deterministic_id(self):
        pool = AsyncMock()
        team = ["support@heygaia.io", "aryan@heygaia.io"]

        with patch.object(RedisPoolManager, "get_pool", AsyncMock(return_value=pool)):
            await enqueue_support_emails(
                SupportEmails(request_id=REQUEST_ID, ticket_id=TICKET_ID, support_emails=team)
            )

        jobs = [
            (c.args[0], c.args[1:], c.kwargs["_job_id"]) for c in pool.enqueue_job.await_args_list
        ]
        assert jobs == [
            (
                SUPPORT_TEAM_EMAIL_TASK,
                (REQUEST_ID, "support@heygaia.io"),
                f"supportmail:{TICKET_ID}:team:support@heygaia.io",
            ),
            (
                SUPPORT_TEAM_EMAIL_TASK,
                (REQUEST_ID, "aryan@heygaia.io"),
                f"supportmail:{TICKET_ID}:team:aryan@heygaia.io",
            ),
            (SUPPORT_USER_EMAIL_TASK, (REQUEST_ID,), f"supportmail:{TICKET_ID}:user"),
        ]

    async def test_a_redis_failure_propagates(self):
        pool = AsyncMock()
        pool.enqueue_job.side_effect = ConnectionError("redis down")

        with patch.object(RedisPoolManager, "get_pool", AsyncMock(return_value=pool)):
            with pytest.raises(ConnectionError):
                await enqueue_support_emails(
                    SupportEmails(
                        request_id=REQUEST_ID, ticket_id=TICKET_ID, support_emails=[SUPPORT_EMAIL]
                    )
                )

    def test_both_jobs_are_registered_with_the_worker_under_the_names_they_are_enqueued_by(self):
        registered = {getattr(f, "name", None): f for f in TASK_FUNCTIONS}

        task = registered[SUPPORT_TEAM_EMAIL_TASK]
        assert isinstance(task, Function)
        assert task.max_tries == SUPPORT_EMAIL_MAX_TRIES
        task = registered[SUPPORT_USER_EMAIL_TASK]
        assert isinstance(task, Function)
        assert task.max_tries == SUPPORT_EMAIL_MAX_TRIES
