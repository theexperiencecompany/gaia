"""
Integration tests for Background Worker Task Lifecycle (ARQ).

Tests the real ARQ task functions with mocked I/O boundaries (Postgres,
Redis, external services). Verifies that each task function:
- Calls the correct service/DB methods
- Handles success and error paths
- Returns meaningful result messages
- Processes data correctly before delegating to services
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from freezegun import freeze_time as _freeze_time
import pytest

from app.constants.nurture import NurtureAudience
from app.models.user_models import OnboardingPhase, UserDocument
from app.workers.task_envelope import ArqJobContext
from app.workers.tasks.cleanup_tasks import cleanup_stuck_personalization
from app.workers.tasks.memory_email_tasks import process_gmail_emails_to_memory
from app.workers.tasks.onboarding_tasks import process_onboarding_intelligence_task
from app.workers.tasks.user_tasks import check_inactive_users
from shared.py.ids import new_object_id

# freezegun's module-restore logic collides with the transformers library
# (references to torch at class-definition scope). Ignoring transformers
# avoids NameError: name 'torch' is not defined during freeze_time teardown.
_FREEZEGUN_IGNORE = ["transformers"]


def freeze_time(*args, **kwargs):
    """Pass ignore=['transformers'] on every call."""
    kwargs.setdefault("ignore", _FREEZEGUN_IGNORE)
    return _freeze_time(*args, **kwargs)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

FAKE_USER_ID = "507f1f77bcf86cd799439011"
FAKE_REMINDER_ID = new_object_id()
ARQ_CTX: ArqJobContext = {}

# ---------------------------------------------------------------------------
# TEST 1: Reminder task execution
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# TEST 2: Email memory extraction (process_gmail_emails_to_memory)
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestEmailMemoryExtraction:
    """Verify the email memory task delegates to process_gmail_to_memory."""

    async def test_already_processed_short_circuits(self):
        """If emails are already processed, return early."""

        with patch("app.workers.tasks.memory_email_tasks.process_gmail_to_memory") as mock_proc:
            mock_proc.return_value = {
                "already_processed": True,
                "total": 0,
                "successful": 0,
            }

            result = await process_gmail_emails_to_memory(ARQ_CTX, FAKE_USER_ID)

            mock_proc.assert_awaited_once_with(FAKE_USER_ID)
            assert "already processed" in result

    async def test_successful_processing(self):
        """Successful run should report total and successful counts."""

        with patch("app.workers.tasks.memory_email_tasks.process_gmail_to_memory") as mock_proc:
            mock_proc.return_value = {
                "already_processed": False,
                "total": 50,
                "successful": 48,
                "failed": 2,
                "processing_complete": True,
            }

            result = await process_gmail_emails_to_memory(ARQ_CTX, FAKE_USER_ID)

            assert "48/50" in result
            assert "completed" in result.lower()

    async def test_incomplete_processing_reports_failure(self):
        """When processing is incomplete, the message should reflect failure."""

        with patch("app.workers.tasks.memory_email_tasks.process_gmail_to_memory") as mock_proc:
            mock_proc.return_value = {
                "already_processed": False,
                "total": 50,
                "successful": 20,
                "failed": 30,
                "processing_complete": False,
            }

            result = await process_gmail_emails_to_memory(ARQ_CTX, FAKE_USER_ID)

            assert "failed" in result.lower()
            assert "30" in result


# ---------------------------------------------------------------------------
# TEST 3: Cleanup task safety (cleanup_stuck_personalization)
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestCleanupTaskSafety:
    """Verify cleanup only touches stuck users, not active/completed ones."""

    async def test_cleanup_requeues_stuck_users(self):
        """Stuck users at PERSONALIZATION_PENDING phase should be re-queued."""

        stuck_user_id = new_object_id()
        stuck_user = UserDocument(
            email="user@example.com",
            id=stuck_user_id,
            onboarding={"phase": OnboardingPhase.PERSONALIZATION_PENDING.value},
            updated_at=datetime(2026, 3, 31, 10, 0, 0, tzinfo=UTC),
        )

        with (
            patch(
                "app.workers.tasks.cleanup_tasks.user_repository.find_stuck_personalization",
                new_callable=AsyncMock,
                return_value=[stuck_user],
            ),
            patch(
                "app.workers.tasks.cleanup_tasks.is_intelligence_job_live",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "app.workers.tasks.cleanup_tasks.enqueue_gmail_personalization",
                new_callable=AsyncMock,
                return_value="job-123",
            ) as mock_enqueue,
        ):
            result = await cleanup_stuck_personalization(ARQ_CTX, max_age_minutes=30)

            # Verify re-queue was called with the correct user id
            mock_enqueue.assert_awaited_once_with(stuck_user_id)

            assert "1 re-queued" in result
            assert "0 errors" in result

    async def test_cleanup_no_stuck_users(self):
        """When no stuck users exist, return a clean message."""

        with patch(
            "app.workers.tasks.cleanup_tasks.user_repository.find_stuck_personalization",
            new_callable=AsyncMock,
            return_value=[],
        ):
            result = await cleanup_stuck_personalization(ARQ_CTX, max_age_minutes=30)

            assert "No stuck users found" in result

    async def test_cleanup_handles_enqueue_failure_gracefully(self):
        """If enqueue_gmail_personalization returns None for a user, count it as an error."""

        stuck_user = UserDocument(
            email="user@example.com",
            id=new_object_id(),
            onboarding={"phase": OnboardingPhase.PERSONALIZATION_PENDING.value},
            updated_at=datetime(2026, 3, 30, tzinfo=UTC),
        )

        with (
            patch(
                "app.workers.tasks.cleanup_tasks.user_repository.find_stuck_personalization",
                new_callable=AsyncMock,
                return_value=[stuck_user],
            ),
            patch(
                "app.workers.tasks.cleanup_tasks.is_intelligence_job_live",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "app.workers.tasks.cleanup_tasks.enqueue_gmail_personalization",
                new_callable=AsyncMock,
                return_value=None,  # None means enqueue failed
            ),
        ):
            result = await cleanup_stuck_personalization(ARQ_CTX, max_age_minutes=30)

            assert "0 re-queued" in result
            assert "1 errors" in result

    async def test_cleanup_handles_db_error(self):
        """If the DB query itself fails, return an error message rather than crashing."""

        with patch(
            "app.workers.tasks.cleanup_tasks.user_repository.find_stuck_personalization",
            new_callable=AsyncMock,
            side_effect=RuntimeError("Postgres down"),
        ):
            result = await cleanup_stuck_personalization(ARQ_CTX, max_age_minutes=30)

            assert "Error" in result
            assert "Postgres down" in result


# ---------------------------------------------------------------------------
# TEST 4: Task error handling (various tasks with invalid input)
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestTaskErrorHandling:
    """Verify tasks do not silently swallow errors on invalid input."""

    async def test_email_task_propagates_processor_error(self):
        """If process_gmail_to_memory raises, it should propagate."""

        with patch("app.workers.tasks.memory_email_tasks.process_gmail_to_memory") as mock_proc:
            mock_proc.side_effect = ValueError("Invalid user ID format")

            with pytest.raises(ValueError, match="Invalid user ID format"):
                await process_gmail_emails_to_memory(ARQ_CTX, "bad-id")

    async def test_onboarding_task_reports_service_error(self):
        """If the intelligence service raises, the task catches it and returns a failure message."""

        with patch(
            "app.services.onboarding.intelligence_service.process_onboarding_intelligence",
            new_callable=AsyncMock,
            side_effect=RuntimeError("LLM timeout"),
        ):
            result = await process_onboarding_intelligence_task(ARQ_CTX, FAKE_USER_ID)

            assert "failed" in result.lower()
            assert "LLM timeout" in result
            assert FAKE_USER_ID in result


# ---------------------------------------------------------------------------
# TEST 5: Workflow task execution
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# TEST 7: User task (check_inactive_users)
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestUserTasks:
    """Verify inactive user detection and email sending."""

    @freeze_time("2026-04-01T12:00:00Z")
    async def test_check_inactive_users_sends_emails(self):
        """Inactive users older than 7 days should receive an email."""

        inactive_user = UserDocument(
            id=new_object_id(),
            email="inactive@example.com",
            name="Inactive User",
            last_active_at=datetime(2026, 3, 20, tzinfo=UTC),
        )

        with (
            patch(
                "app.workers.tasks.user_tasks.user_repository.find_by_activity_status",
                new_callable=AsyncMock,
                return_value=[inactive_user],
            ),
            patch(
                "app.workers.tasks.user_tasks.user_repository.record_inactive_email",
                new_callable=AsyncMock,
            ) as mock_record,
            patch(
                "app.workers.tasks.user_tasks.nurture_audience",
                new=AsyncMock(return_value=NurtureAudience.HAS_ACCESS),
            ),
            patch("app.services.email.send_inactive_user_email") as mock_send,
        ):
            result = await check_inactive_users(ARQ_CTX)

            mock_send.assert_awaited_once_with(
                "inactive@example.com",
                inactive_user.id,
                "Inactive User",
            )
            mock_record.assert_awaited_once_with(inactive_user.id, 1)
            assert "1 inactive users" in result
            assert "sent 1 emails" in result

    @freeze_time("2026-04-01T12:00:00Z")
    async def test_check_inactive_users_no_inactive(self):
        """When no inactive users are found, report zero."""

        with patch(
            "app.workers.tasks.user_tasks.user_repository.find_by_activity_status",
            new_callable=AsyncMock,
            return_value=[],
        ):
            result = await check_inactive_users(ARQ_CTX)

            assert "0 inactive users" in result
            assert "sent 0 emails" in result

    @freeze_time("2026-04-01T12:00:00Z")
    async def test_check_inactive_users_email_failure_counted(self):
        """When sending an email fails, count it as a failure but continue."""

        users = [
            UserDocument(
                id=new_object_id(),
                email="fail@example.com",
                name="Fail User",
                last_active_at=datetime(2026, 3, 15, tzinfo=UTC),
            ),
            UserDocument(
                id=new_object_id(),
                email="ok@example.com",
                name="OK User",
                last_active_at=datetime(2026, 3, 15, tzinfo=UTC),
            ),
        ]

        with (
            patch(
                "app.workers.tasks.user_tasks.user_repository.find_by_activity_status",
                new_callable=AsyncMock,
                return_value=users,
            ),
            patch(
                "app.workers.tasks.user_tasks.user_repository.record_inactive_email",
                new_callable=AsyncMock,
            ),
            patch(
                "app.workers.tasks.user_tasks.nurture_audience",
                new=AsyncMock(return_value=NurtureAudience.HAS_ACCESS),
            ),
            patch("app.services.email.send_inactive_user_email") as mock_send,
        ):
            # First call raises, second succeeds
            mock_send.side_effect = [
                ConnectionError("SMTP down"),
                None,
            ]

            result = await check_inactive_users(ARQ_CTX)

            assert mock_send.await_count == 2
            # Only 1 email sent successfully
            assert "sent 1 emails" in result


# ---------------------------------------------------------------------------
# TEST 8: Onboarding task
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestOnboardingTask:
    """Verify onboarding task delegates correctly."""

    async def test_onboarding_intelligence_task_success(self):
        """Successful run should call the Gmail personalization pipeline and return a message naming the user."""

        with patch(
            "app.services.onboarding.intelligence_service.process_onboarding_intelligence",
            new_callable=AsyncMock,
        ) as mock_service:
            result = await process_onboarding_intelligence_task(ARQ_CTX, FAKE_USER_ID)

            mock_service.assert_awaited_once_with(FAKE_USER_ID)
            assert result == f"Gmail personalization completed for user {FAKE_USER_ID}"


# ---------------------------------------------------------------------------
# TEST 9: Workflow generation task
# ---------------------------------------------------------------------------
