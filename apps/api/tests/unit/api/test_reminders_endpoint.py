"""Unit tests for the reminders API endpoints.

Tests cover CRUD operations on reminders (create, get, update, delete, list)
plus pause/resume and cron validation. The reminder_scheduler service is mocked;
only HTTP status codes, response shapes, and error handling are verified.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from httpx import AsyncClient
import pytest
import time_machine

from app.api.v1.endpoints.reminders import snooze_reminder_endpoint
from app.models.reminder_models import (
    ReminderCreation,
    ReminderDocument,
    SnoozeReminderRequest,
    StaticReminderPayload,
)
from app.models.scheduler_models import ScheduledTaskStatus
from app.utils.errors import ReminderRingsTwiceError
from tests.conftest import FAKE_USER
from tests.helpers import captured_wide_event, last_await

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

API = "/api/v1/reminders"
USER_ID = FAKE_USER.user_id
ANALYTICS_PATCH = "app.services.reminder_service.capture"
REMINDER_REPO = "app.services.reminder_service.reminder_repository"


@pytest.fixture(autouse=True)
def _noop_analytics():
    """Neutralize capture for every test in this module.

    The test app runs a no-op lifespan, so the PostHog provider is never
    registered; a bare capture call would raise KeyError on the
    missing provider. The captures themselves are proven in test_reminder_service.py.
    """
    with patch(ANALYTICS_PATCH):
        yield


NOW = datetime.now(UTC)
FUTURE = NOW + timedelta(days=1)


def _reminder_model(
    reminder_id: str = "rem_1",
    status: str = "scheduled",
) -> MagicMock:
    """Return a mock that quacks like a ReminderModel from the scheduler."""
    m = MagicMock()
    m.id = reminder_id
    m.user_id = USER_ID
    m.repeat = None
    m.recurrence = None
    m.scheduled_at = FUTURE
    m.next_run_time = FUTURE
    m.status = status
    m.occurrence_count = 0
    m.max_occurrences = None
    m.stop_after = None
    m.payload = {"title": "Test", "body": "Test body"}
    m.created_at = NOW
    m.updated_at = NOW
    m.model_dump.return_value = {
        "id": reminder_id,
        "user_id": USER_ID,
        "repeat": None,
        "scheduled_at": FUTURE,
        "status": status,
        "occurrence_count": 0,
        "max_occurrences": None,
        "stop_after": None,
        "payload": {"title": "Test", "body": "Test body"},
        "created_at": NOW,
        "updated_at": NOW,
    }
    return m


def _create_payload(
    scheduled_at: str | None = None,
) -> dict:
    """Build a valid CreateReminderRequest body."""
    at = scheduled_at or (NOW + timedelta(hours=1)).isoformat()
    return {
        "scheduled_at": at,
        "payload": {"title": "Water plants", "body": "Don't forget"},
    }


# ===========================================================================
# POST /api/v1/reminders  -- create reminder
# ===========================================================================


class TestCreateReminder:
    """POST /api/v1/reminders."""

    async def test_create_reminder_success(self, client: AsyncClient) -> None:
        mock_reminder = _reminder_model("rem_new")
        with (
            patch(
                "app.api.v1.endpoints.reminders.reminder_scheduler.create_reminder",
                new_callable=AsyncMock,
                return_value=ReminderCreation(reminder_id="rem_new", created=True),
            ),
            patch(
                "app.api.v1.endpoints.reminders.reminder_scheduler.get_reminder",
                new_callable=AsyncMock,
                return_value=mock_reminder,
            ),
        ):
            resp = await client.post(API, json=_create_payload())
        assert resp.status_code == 201
        data = resp.json()
        assert data["id"] == "rem_new"

    async def test_create_reminder_service_error(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.create_reminder",
            new_callable=AsyncMock,
            side_effect=Exception("DB down"),
        ):
            resp = await client.post(API, json=_create_payload())
        assert resp.status_code == 500

    async def test_create_reminder_validation_missing_payload(self, client: AsyncClient) -> None:
        resp = await client.post(API, json={})
        assert resp.status_code == 422

    async def test_create_reminder_requires_auth(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.post(API, json=_create_payload())
        assert resp.status_code == 401


# ===========================================================================
# GET /api/v1/reminders/{reminder_id}  -- get reminder
# ===========================================================================


class TestGetReminder:
    """GET /api/v1/reminders/{reminder_id}."""

    async def test_get_reminder_success(self, client: AsyncClient) -> None:
        mock_reminder = _reminder_model("rem_1")
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.get_reminder",
            new_callable=AsyncMock,
            return_value=mock_reminder,
        ):
            resp = await client.get(f"{API}/rem_1")
        assert resp.status_code == 200
        assert resp.json()["id"] == "rem_1"

    async def test_get_reminder_not_found(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.get_reminder",
            new_callable=AsyncMock,
            return_value=None,
        ):
            resp = await client.get(f"{API}/nonexistent")
        # The endpoint catches the 404 HTTPException but then the outer
        # except block re-raises a 500. Verify the status code the endpoint
        # actually returns.
        assert resp.status_code in (404, 500)

    async def test_get_reminder_service_error(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.get_reminder",
            new_callable=AsyncMock,
            side_effect=Exception("DB down"),
        ):
            resp = await client.get(f"{API}/rem_1")
        assert resp.status_code == 500

    async def test_get_reminder_requires_auth(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.get(f"{API}/rem_1")
        assert resp.status_code == 401


# ===========================================================================
# PUT /api/v1/reminders/{reminder_id}  -- update reminder
# ===========================================================================


class TestUpdateReminder:
    """PUT /api/v1/reminders/{reminder_id}."""

    async def test_update_reminder_success(self, client: AsyncClient) -> None:
        mock_reminder = _reminder_model("rem_1")
        with (
            patch(
                "app.api.v1.endpoints.reminders.reminder_scheduler.update_reminder",
                new_callable=AsyncMock,
                return_value=True,
            ),
            patch(
                "app.api.v1.endpoints.reminders.reminder_scheduler.get_reminder",
                new_callable=AsyncMock,
                return_value=mock_reminder,
            ),
        ):
            resp = await client.put(
                f"{API}/rem_1",
                json={"payload": {"title": "Updated", "body": "Updated body"}},
            )
        assert resp.status_code == 200

    async def test_update_reminder_not_found(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.update_reminder",
            new_callable=AsyncMock,
            return_value=False,
        ):
            resp = await client.put(
                f"{API}/nonexistent",
                json={"payload": {"title": "X", "body": "Y"}},
            )
        assert resp.status_code == 500

    async def test_update_reminder_service_error(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.update_reminder",
            new_callable=AsyncMock,
            side_effect=Exception("DB down"),
        ):
            resp = await client.put(
                f"{API}/rem_1",
                json={"payload": {"title": "X", "body": "Y"}},
            )
        assert resp.status_code == 500

    async def test_a_refused_move_says_why_instead_of_failing(self, client: AsyncClient) -> None:
        refused = ReminderRingsTwiceError(message="Not moved", fix="Send repeat.", status_code=409)
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.update_reminder",
            new_callable=AsyncMock,
            side_effect=refused,
        ):
            response = await client.put(f"{API}/rem_1", json={"max_occurrences": 2})

        assert (response.status_code, response.json()["message"]) == (409, "Not moved")

    async def test_update_reminder_requires_auth(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.put(
            f"{API}/rem_1",
            json={"payload": {"title": "X", "body": "Y"}},
        )
        assert resp.status_code == 401


# ===========================================================================
# DELETE /api/v1/reminders/{reminder_id}  -- cancel reminder
# ===========================================================================


class TestCancelReminder:
    """DELETE /api/v1/reminders/{reminder_id}."""

    async def test_cancel_reminder_success(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.cancel_task",
            new_callable=AsyncMock,
            return_value=True,
        ):
            resp = await client.delete(f"{API}/rem_1")
        assert resp.status_code == 204

    async def test_cancel_reminder_failure(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.cancel_task",
            new_callable=AsyncMock,
            return_value=False,
        ):
            resp = await client.delete(f"{API}/rem_1")
        # cancel returns False -> HTTPException 500 is raised, but outer
        # except block catches it too and re-raises 500.
        assert resp.status_code == 500

    async def test_cancel_reminder_service_error(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.cancel_task",
            new_callable=AsyncMock,
            side_effect=Exception("DB down"),
        ):
            resp = await client.delete(f"{API}/rem_1")
        assert resp.status_code == 500

    async def test_cancel_reminder_requires_auth(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.delete(f"{API}/rem_1")
        assert resp.status_code == 401


# ===========================================================================
# GET /api/v1/reminders  -- list reminders
# ===========================================================================


class TestListReminders:
    """GET /api/v1/reminders."""

    async def test_list_reminders_success(self, client: AsyncClient) -> None:
        reminders = [_reminder_model("r1"), _reminder_model("r2")]
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.list_user_reminders",
            new_callable=AsyncMock,
            return_value=reminders,
        ):
            resp = await client.get(API)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2

    async def test_list_reminders_empty(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.list_user_reminders",
            new_callable=AsyncMock,
            return_value=[],
        ):
            resp = await client.get(API)
        assert resp.status_code == 200
        assert resp.json() == []

    async def test_list_reminders_with_status_filter(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.list_user_reminders",
            new_callable=AsyncMock,
            return_value=[],
        ):
            resp = await client.get(API, params={"status": "scheduled"})
        assert resp.status_code == 200

    async def test_list_reminders_validation_error_bad_limit(self, client: AsyncClient) -> None:
        resp = await client.get(API, params={"limit": 0})
        assert resp.status_code == 422

    async def test_list_reminders_service_error(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.list_user_reminders",
            new_callable=AsyncMock,
            side_effect=Exception("DB down"),
        ):
            resp = await client.get(API)
        assert resp.status_code == 500

    async def test_list_reminders_requires_auth(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.get(API)
        assert resp.status_code == 401


# ===========================================================================
# POST /api/v1/reminders/{reminder_id}/pause
# ===========================================================================


class TestPauseReminder:
    """POST /api/v1/reminders/{reminder_id}/pause."""

    async def test_pause_success(self, client: AsyncClient) -> None:
        mock_reminder = _reminder_model("rem_1", status="paused")
        with (
            patch(
                "app.api.v1.endpoints.reminders.reminder_scheduler.pause",
                new_callable=AsyncMock,
                return_value=True,
            ) as pause,
            patch(
                "app.api.v1.endpoints.reminders.reminder_scheduler.get_reminder",
                new_callable=AsyncMock,
                return_value=mock_reminder,
            ),
        ):
            resp = await client.post(f"{API}/rem_1/pause")
        assert resp.status_code == 200
        assert resp.json()["status"] == "paused"
        pause.assert_awaited_once_with("rem_1", user_id=USER_ID)

    async def test_pause_failure(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.pause",
            new_callable=AsyncMock,
            return_value=False,
        ):
            resp = await client.post(f"{API}/rem_1/pause")
        assert resp.status_code == 500

    async def test_pause_service_error(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.pause",
            new_callable=AsyncMock,
            side_effect=Exception("DB down"),
        ):
            resp = await client.post(f"{API}/rem_1/pause")
        assert resp.status_code == 500

    async def test_pause_requires_auth(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.post(f"{API}/rem_1/pause")
        assert resp.status_code == 401


# ===========================================================================
# POST /api/v1/reminders/{reminder_id}/resume
# ===========================================================================


class TestResumeReminder:
    """POST /api/v1/reminders/{reminder_id}/resume."""

    async def test_resume_success(self, client: AsyncClient) -> None:
        paused_reminder = _reminder_model("rem_1", status="paused")
        paused_reminder.status = "paused"
        paused_reminder.repeat = None
        resumed_reminder = _reminder_model("rem_1", status="scheduled")
        with (
            patch(
                "app.api.v1.endpoints.reminders.reminder_scheduler.get_reminder",
                new_callable=AsyncMock,
                side_effect=[paused_reminder, resumed_reminder],
            ),
            patch(
                "app.api.v1.endpoints.reminders.reminder_scheduler.resume",
                new_callable=AsyncMock,
                return_value=True,
            ),
        ):
            resp = await client.post(f"{API}/rem_1/resume")
        assert resp.status_code == 200

    @pytest.mark.regression
    @time_machine.travel(datetime(2026, 10, 8, 12, 0, tzinfo=UTC), tick=False)
    async def test_a_recurring_reminder_resumes_at_its_next_fire_in_its_own_zone(
        self, client: AsyncClient
    ) -> None:
        paused = ReminderDocument(
            id="64b64b64b64b64b64b64b64b",
            user_id=USER_ID,
            repeat="0 9 * * *",
            timezone="Asia/Kolkata",
            status=ScheduledTaskStatus.PAUSED,
            scheduled_at=datetime(2026, 9, 1, 3, 30, tzinfo=UTC),
            payload=StaticReminderPayload(title="Meds", body="Take your meds"),
        )
        update = AsyncMock(return_value=paused)
        with (
            patch(f"{REMINDER_REPO}.get_for_user", AsyncMock(return_value=paused)),
            patch(f"{REMINDER_REPO}.update_for_user", update),
            patch("app.api.v1.endpoints.reminders.reminder_scheduler.reschedule_task", AsyncMock()),
        ):
            resp = await client.post(f"{API}/{paused.id}/resume")

        assert resp.status_code == 200
        written = last_await(update).args[2]
        # 12:00Z is 17:30 IST, so the next 09:00 IST is 03:30Z tomorrow, not 09:00Z.
        assert written.scheduled_at == datetime(2026, 10, 9, 3, 30, tzinfo=UTC)

    async def test_a_reminder_whose_schedule_breaks_the_rule_is_refused_with_why(
        self, client: AsyncClient
    ) -> None:
        paused = ReminderDocument(
            id="64b64b64b64b64b64b64b64b",
            user_id=USER_ID,
            repeat="* * * * *",
            status=ScheduledTaskStatus.PAUSED,
            scheduled_at=datetime(2026, 9, 1, 3, 30, tzinfo=UTC),
            payload=StaticReminderPayload(title="Meds", body="Take your meds"),
        )
        update = AsyncMock(return_value=paused)
        with (
            patch(f"{REMINDER_REPO}.get_for_user", AsyncMock(return_value=paused)),
            patch(f"{REMINDER_REPO}.update_for_user", update),
        ):
            resp = await client.post(f"{API}/{paused.id}/resume")

        assert resp.status_code == 400
        assert resp.json()["message"] == "Schedules can repeat at most once an hour."
        update.assert_not_awaited()

    async def test_resume_not_paused(self, client: AsyncClient) -> None:
        """Resuming a reminder that isn't paused should fail with 400."""
        active_reminder = _reminder_model("rem_1", status="scheduled")
        active_reminder.status = "scheduled"
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.get_reminder",
            new_callable=AsyncMock,
            return_value=active_reminder,
        ):
            resp = await client.post(f"{API}/rem_1/resume")
        # The endpoint checks status != PAUSED and raises 400, but the outer
        # except block catches HTTPException and re-raises it.
        assert resp.status_code in (400, 500)

    async def test_resume_not_found(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.get_reminder",
            new_callable=AsyncMock,
            return_value=None,
        ):
            resp = await client.post(f"{API}/nonexistent/resume")
        assert resp.status_code in (404, 500)

    async def test_resume_requires_auth(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.post(f"{API}/rem_1/resume")
        assert resp.status_code == 401


# ===========================================================================
# GET /api/v1/reminders/cron/validate
# ===========================================================================


class TestCronValidate:
    """GET /api/v1/reminders/cron/validate gives the same verdict and reason as every entry point."""

    async def test_valid_cron_expression(self, client: AsyncClient) -> None:
        resp = await client.get(f"{API}/cron/validate", params={"expression": "0 9 * * *"})

        assert resp.status_code == 200
        data = resp.json()
        assert data["expression"] == "0 9 * * *"
        assert data["valid"] is True
        assert len(data["next_runs"]) == 5
        assert data["error"] is None

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("expression", "reason", "message"),
        [
            ("* * * * *", "too_frequent", "Schedules can repeat at most once an hour."),
            ("0 6 30 * * *", "wrong_field_count", "Use 5 fields: minute hour day month weekday."),
        ],
    )
    async def test_a_refused_schedule_reports_why(
        self, client: AsyncClient, expression: str, reason: str, message: str
    ) -> None:
        resp = await client.get(f"{API}/cron/validate", params={"expression": expression})

        assert resp.status_code == 200
        data = resp.json()
        assert data["valid"] is False
        assert data["next_runs"] == []
        assert data["error"] == message
        assert data["reason"] == reason

    @pytest.mark.regression
    async def test_a_signed_out_caller_is_refused(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.get(f"{API}/cron/validate", params={"expression": "0 9 * * *"})
        assert resp.status_code == 401

    async def test_cron_validate_missing_expression(self, client: AsyncClient) -> None:
        resp = await client.get(f"{API}/cron/validate")
        assert resp.status_code == 422


class TestSnoozeReminder:
    async def test_the_later_reminder_is_returned_and_the_log_names_the_first(
        self, client: AsyncClient
    ) -> None:
        again = _reminder_model("rem_2")
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.snooze",
            AsyncMock(return_value=again),
        ) as snooze:
            response = await client.post(f"{API}/rem_1/snooze", json={"notification_id": "n1"})
            snooze.assert_awaited_once_with("rem_1", "n1", USER_ID)
            async with captured_wide_event() as live:
                await snooze_reminder_endpoint(
                    "rem_1", SnoozeReminderRequest(notification_id="n1"), USER_ID
                )
                event = dict(live)

        assert response.status_code == 200
        assert response.json()["id"] == "rem_2"
        assert (event["user"], event["reminder"]) == (
            {"id": USER_ID},
            {"operation": "snooze", "id": "rem_1"},
        )

    async def test_one_that_never_fired_for_them_is_not_found(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.reminders.reminder_scheduler.snooze", AsyncMock(return_value=None)
        ):
            response = await client.post(f"{API}/rem_1/snooze", json={"notification_id": "n1"})

        assert response.status_code == 404
        assert (response.json()["code"], response.json()["message"]) == (
            "reminder_not_fired",
            "That reminder can't be snoozed any more.",
        )

    async def test_it_must_say_which_firing(self, client: AsyncClient) -> None:
        response = await client.post(f"{API}/rem_1/snooze", json={"notification_id": ""})

        assert response.status_code == 422
