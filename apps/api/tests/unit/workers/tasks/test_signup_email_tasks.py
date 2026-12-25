"""Unit tests for app.workers.tasks.signup_email_tasks.

The failure path is swallowed, so the wide event is the only place a lost welcome email shows.
The stamp is what makes a re-run a no-op, and its absence is what the recovery sweep selects on.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

from arq.connections import ArqRedis
import pytest

from app.constants.email import WELCOME_EMAIL_RESEND_WINDOW
from app.constants.log_tags import LogTag
from app.models.user_models import UserDocument
from app.services.email.signup_delivery import enqueue_signup_emails, signup_email_job_id
from app.workers.tasks.signup_email_tasks import deliver_signup_emails
from tests.helpers import captured_wide_event

MODULE = "app.workers.tasks.signup_email_tasks"

USER_ID = "507f1f77bcf86cd799439011"
OTHER_USER_ID = "507f1f77bcf86cd799439012"


def _user(**overrides) -> UserDocument:
    """Build the stored signup row the job reads; no stamp means the welcome email is owed."""
    fields: dict = {
        "id": USER_ID,
        "email": "bob@test.com",
        "name": "Bob",
        "created_at": datetime.now(UTC),
    }
    fields.update(overrides)
    return UserDocument(**fields)


@pytest.fixture
def stored_user():
    with patch(f"{MODULE}.user_repository.get", AsyncMock(return_value=_user())) as mock_get:
        yield mock_get


@pytest.fixture
def mock_stamp():
    with patch(f"{MODULE}.user_repository.stamp_welcome_email", new_callable=AsyncMock) as mock_fn:
        yield mock_fn


@pytest.fixture
def mock_send_welcome_email():
    with patch(f"{MODULE}.send_welcome_email", new_callable=AsyncMock) as mock_fn:
        yield mock_fn


@pytest.fixture
def hung_esp_call():
    """Return an ESP stub that accepts the call and never answers."""

    async def _hang(*_args: str, **_kwargs: str) -> None:
        await asyncio.Event().wait()

    return _hang


class _DedupingPool:
    """Stands in for ArqRedis: an enqueue whose _job_id is already known is dropped and returns None."""

    def __init__(self) -> None:
        self.job_ids: list[str] = []

    async def enqueue_job(self, function: str, *args: str, **kwargs: str) -> MagicMock | None:
        job_id = kwargs["_job_id"]
        if job_id in self.job_ids:
            return None
        self.job_ids.append(job_id)
        return MagicMock(function=function, args=args)


class TestEnqueueSignupEmails:
    async def test_a_second_enqueue_for_the_same_user_is_a_no_op(self):
        """The deterministic job id must stop a later sweep or retried callback from producing a second job."""
        pool = _DedupingPool()
        queue = cast(ArqRedis, pool)  # only enqueue_job is used

        first = await enqueue_signup_emails(queue, USER_ID)
        second = await enqueue_signup_emails(queue, USER_ID)

        assert first is not None
        assert second is None
        assert pool.job_ids == [signup_email_job_id(USER_ID)]

    async def test_a_different_user_gets_its_own_job(self):
        pool = _DedupingPool()
        queue = cast(ArqRedis, pool)  # only enqueue_job is used

        await enqueue_signup_emails(queue, USER_ID)
        await enqueue_signup_emails(queue, OTHER_USER_ID)

        assert pool.job_ids == [
            signup_email_job_id(USER_ID),
            signup_email_job_id(OTHER_USER_ID),
        ]


class TestDeliverSignupEmails:
    async def test_the_welcome_email_goes_out_and_is_stamped(
        self, stored_user, mock_stamp, mock_send_welcome_email
    ):
        """Without the durable stamp, a re-run double-sends and the sweep keeps re-selecting the user."""
        async with captured_wide_event() as event:
            result = await deliver_signup_emails({}, USER_ID)

        stored_user.assert_awaited_once_with(USER_ID)
        mock_send_welcome_email.assert_awaited_once_with("bob@test.com", "Bob", user_id=USER_ID)
        mock_stamp.assert_awaited_once_with(USER_ID)
        assert result == f"Welcome email attempted for {USER_ID}"
        assert "skipped" not in event

    async def test_an_already_stamped_welcome_email_is_not_repeated(
        self, mock_stamp, mock_send_welcome_email
    ):
        """The stamp is what stops a re-run (after a worker died mid-send) from mailing the user twice."""
        already = _user(welcome_email_sent_at=datetime.now(UTC))
        with patch(f"{MODULE}.user_repository.get", AsyncMock(return_value=already)):
            async with captured_wide_event() as event:
                result = await deliver_signup_emails({}, USER_ID)

        mock_send_welcome_email.assert_not_awaited()
        mock_stamp.assert_not_awaited()
        assert event["skipped"] is True
        assert result == f"skip {USER_ID}: the welcome email already landed"

    async def test_a_welcome_email_past_the_idempotency_window_is_not_resent(
        self, mock_stamp, mock_send_welcome_email
    ):
        """Resend forgets the welcome key after 24h; a send older than that could be a second copy."""
        stale = _user(created_at=datetime.now(UTC) - timedelta(hours=25))
        with patch(f"{MODULE}.user_repository.get", AsyncMock(return_value=stale)):
            async with captured_wide_event() as event:
                result = await deliver_signup_emails({}, USER_ID)

        mock_send_welcome_email.assert_not_awaited()
        mock_stamp.assert_not_awaited()
        assert event["welcome_email_abandoned"] is True
        assert event["skipped"] is True
        assert result == f"skip {USER_ID}: too late for a welcome email"

    async def test_a_welcome_email_exactly_at_the_window_edge_still_goes_out(
        self, mock_stamp, mock_send_welcome_email
    ):
        now = datetime(2026, 9, 14, 12, 0, tzinfo=UTC)
        edge = _user(created_at=now - WELCOME_EMAIL_RESEND_WINDOW)
        with (
            patch(f"{MODULE}.user_repository.get", AsyncMock(return_value=edge)),
            patch(f"{MODULE}.datetime") as mock_datetime,
        ):
            mock_datetime.now.return_value = now
            await deliver_signup_emails({}, USER_ID)

        mock_send_welcome_email.assert_awaited_once_with("bob@test.com", "Bob", user_id=USER_ID)

    async def test_a_deleted_user_is_skipped_rather_than_mailed(
        self, mock_stamp, mock_send_welcome_email
    ):
        with patch(f"{MODULE}.user_repository.get", AsyncMock(return_value=None)):
            async with captured_wide_event() as event:
                result = await deliver_signup_emails({}, USER_ID)

        mock_send_welcome_email.assert_not_awaited()
        assert event["user"] == {"id": USER_ID}
        assert event["skipped"] is True
        assert result == f"skip {USER_ID}: no user row"

    async def test_a_hung_welcome_email_is_abandoned_after_the_timeout(
        self, stored_user, mock_stamp, mock_send_welcome_email, hung_esp_call
    ):
        """Unbounded, a hung ESP call would block the job for the worker's whole 30-minute timeout."""
        mock_send_welcome_email.side_effect = hung_esp_call

        with patch(f"{MODULE}.SIGNUP_EMAIL_TIMEOUT_SECONDS", 0.01):
            async with captured_wide_event() as event:
                # Far above the bound, so an unbounded wait fails here instead of hanging the suite.
                async with asyncio.timeout(2):
                    await deliver_signup_emails({}, USER_ID)

        assert event["errors"] == [
            {
                "msg": f"{LogTag.OAUTH} Failed to send welcome email to",
                "user": {"id": USER_ID},
                "error": "",
                "error_type": "TimeoutError",
            }
        ]

    async def test_a_welcome_email_failure_is_recorded_and_leaves_no_stamp(
        self, stored_user, mock_stamp, mock_send_welcome_email
    ):
        """A missing stamp hands the email to the recovery sweep; stamping a failure would lose it."""
        mock_send_welcome_email.side_effect = RuntimeError("SMTP error")

        async with captured_wide_event() as event:
            await deliver_signup_emails({}, USER_ID)

        assert event["errors"] == [
            {
                "msg": f"{LogTag.OAUTH} Failed to send welcome email to",
                "user": {"id": USER_ID},
                "error": "SMTP error",
                "error_type": "RuntimeError",
            }
        ]
        mock_stamp.assert_not_awaited()
