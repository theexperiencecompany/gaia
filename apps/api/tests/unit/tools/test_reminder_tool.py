"""Unit tests for app.agents.tools.reminder_tool."""

from datetime import UTC, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import time_machine

from app.agents.tools.reminder_tool import update_reminder_tool
from app.constants.log_tags import LogTag
from app.constants.reminders import REMINDER_ALREADY_EXISTS_RESULT
from app.models.reminder_models import ReminderCreation, ReminderStatus, StaticReminderPayload
from app.utils import errors
from tests.tool_helpers import tool_coroutine

# ---------------------------------------------------------------------------
# Module-level patch for rate limiting
# ---------------------------------------------------------------------------
_rl_patch = patch(
    "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
    new_callable=AsyncMock,
    return_value={},
)
_rl_patch.start()

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

FAKE_USER_ID = "507f1f77bcf86cd799439011"
MODULE = "app.agents.tools.reminder_tool"


def _cfg(
    user_id: str = FAKE_USER_ID,
    user_timezone: str = "Asia/Kolkata",
    conversation_id: str | None = None,
) -> dict[str, Any]:
    configurable: dict[str, Any] = {"user_id": user_id, "user_timezone": user_timezone}
    if conversation_id is not None:
        configurable["conversation_id"] = conversation_id
    return {"configurable": configurable}


def _cfg_no_user() -> dict[str, Any]:
    return {"configurable": {}}


def _reminder_mock(**overrides: Any) -> MagicMock:
    defaults = {
        "id": "rem-1",
        "user_id": FAKE_USER_ID,
        "payload": {"title": "Test", "body": "Body"},
        "status": "scheduled",
    }
    defaults.update(overrides)
    mock = MagicMock()
    mock.model_dump.return_value = defaults
    for k, v in defaults.items():
        setattr(mock, k, v)
    return mock


# ---------------------------------------------------------------------------
# Tests: create_reminder_tool
# ---------------------------------------------------------------------------


class TestCreateReminderTool:
    @patch(f"{MODULE}.reminder_scheduler")
    @patch(f"{MODULE}.CreateReminderToolRequest")
    async def test_happy_path(self, mock_req_cls: MagicMock, mock_scheduler: MagicMock) -> None:
        mock_instance = MagicMock()
        mock_instance.to_create_reminder_request.return_value = MagicMock()
        mock_req_cls.return_value = mock_instance
        mock_scheduler.create_reminder = AsyncMock()

        from app.agents.tools.reminder_tool import create_reminder_tool
        from app.models.reminder_models import StaticReminderPayload

        payload = StaticReminderPayload(title="Wake up", body="Time to wake up")
        result = await tool_coroutine(create_reminder_tool)(
            config=_cfg(),
            payload=payload,
            scheduled_at="2026-03-21 08:00:00",
        )
        assert result == "Reminder created successfully"
        mock_scheduler.create_reminder.assert_awaited_once_with(
            mock_instance.to_create_reminder_request.return_value, user_id=FAKE_USER_ID
        )

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_an_existing_identical_reminder_is_reported_not_claimed_as_new(
        self, mock_scheduler: MagicMock
    ) -> None:
        mock_scheduler.create_reminder = AsyncMock(
            return_value=ReminderCreation(reminder_id="rem-1", created=False)
        )

        from app.agents.tools.reminder_tool import create_reminder_tool

        result = await cast(Any, create_reminder_tool).coroutine(
            config=_cfg(), payload=StaticReminderPayload(title="Tea", body="Now"), delay_seconds=60
        )

        assert result == REMINDER_ALREADY_EXISTS_RESULT

    @patch(f"{MODULE}.reminder_scheduler")
    @patch(f"{MODULE}.CreateReminderToolRequest")
    async def test_source_conversation_id_threaded_from_config(
        self, mock_req_cls: MagicMock, mock_scheduler: MagicMock
    ) -> None:
        mock_instance = MagicMock()
        mock_instance.to_create_reminder_request.return_value = MagicMock()
        mock_req_cls.return_value = mock_instance
        mock_scheduler.create_reminder = AsyncMock()

        from app.agents.tools.reminder_tool import create_reminder_tool
        from app.models.reminder_models import StaticReminderPayload

        payload = StaticReminderPayload(title="Wake up", body="Time to wake up")
        await tool_coroutine(create_reminder_tool)(
            config=_cfg(conversation_id="conv-abc123"),
            payload=payload,
            scheduled_at="2026-03-21 08:00:00",
        )
        assert mock_req_cls.call_args.kwargs["source_conversation_id"] == "conv-abc123"

    async def test_no_user_id(self) -> None:
        from app.agents.tools.reminder_tool import create_reminder_tool
        from app.models.reminder_models import StaticReminderPayload

        payload = StaticReminderPayload(title="Test", body="Body")
        result = await tool_coroutine(create_reminder_tool)(config=_cfg_no_user(), payload=payload)
        assert result == {"error": "User ID is required to create a reminder"}

    @patch(f"{MODULE}.reminder_scheduler")
    @patch(f"{MODULE}.CreateReminderToolRequest", side_effect=ValueError("Invalid cron"))
    async def test_validation_error(
        self, mock_req_cls: MagicMock, mock_scheduler: MagicMock
    ) -> None:
        from app.agents.tools.reminder_tool import create_reminder_tool
        from app.models.reminder_models import StaticReminderPayload

        payload = StaticReminderPayload(title="Test", body="Body")
        result = await tool_coroutine(create_reminder_tool)(config=_cfg(), payload=payload)
        assert "Invalid cron" in result["error"]

    @patch(f"{MODULE}.reminder_scheduler")
    @patch(f"{MODULE}.CreateReminderToolRequest")
    async def test_service_error(self, mock_req_cls: MagicMock, mock_scheduler: MagicMock) -> None:
        mock_instance = MagicMock()
        mock_instance.to_create_reminder_request.return_value = MagicMock()
        mock_req_cls.return_value = mock_instance
        mock_scheduler.create_reminder = AsyncMock(side_effect=RuntimeError("DB down"))

        from app.agents.tools.reminder_tool import create_reminder_tool
        from app.models.reminder_models import StaticReminderPayload

        payload = StaticReminderPayload(title="Test", body="Body")
        result = await tool_coroutine(create_reminder_tool)(config=_cfg(), payload=payload)
        assert "DB down" in result["error"]


# ---------------------------------------------------------------------------
# Tests: list_user_reminders_tool
# ---------------------------------------------------------------------------


class TestListUserRemindersTool:
    @patch(f"{MODULE}.reminder_scheduler")
    async def test_happy_path(self, mock_scheduler: MagicMock) -> None:
        r1 = _reminder_mock(id="r1")
        r2 = _reminder_mock(id="r2")
        mock_scheduler.list_user_reminders = AsyncMock(return_value=[r1, r2])

        from app.agents.tools.reminder_tool import list_user_reminders_tool

        result = await tool_coroutine(list_user_reminders_tool)(config=_cfg())
        assert isinstance(result, list)
        assert len(result) == 2

    async def test_no_user_id(self) -> None:
        from app.agents.tools.reminder_tool import list_user_reminders_tool

        result = await tool_coroutine(list_user_reminders_tool)(config=_cfg_no_user())
        assert result == {"error": "User ID is required to list reminders"}

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_empty_list(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.list_user_reminders = AsyncMock(return_value=[])

        from app.agents.tools.reminder_tool import list_user_reminders_tool

        result = await tool_coroutine(list_user_reminders_tool)(config=_cfg())
        assert result == []

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_service_error(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.list_user_reminders = AsyncMock(side_effect=RuntimeError("err"))

        from app.agents.tools.reminder_tool import list_user_reminders_tool

        result = await tool_coroutine(list_user_reminders_tool)(config=_cfg())
        assert "err" in result["error"]


# ---------------------------------------------------------------------------
# Tests: get_reminder_tool
# ---------------------------------------------------------------------------


class TestGetReminderTool:
    @patch(f"{MODULE}.reminder_scheduler")
    async def test_happy_path(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.get_reminder = AsyncMock(return_value=_reminder_mock())

        from app.agents.tools.reminder_tool import get_reminder_tool

        result = await tool_coroutine(get_reminder_tool)(config=_cfg(), reminder_id="rem-1")
        assert result["id"] == "rem-1"

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_not_found(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.get_reminder = AsyncMock(return_value=None)

        from app.agents.tools.reminder_tool import get_reminder_tool

        result = await tool_coroutine(get_reminder_tool)(config=_cfg(), reminder_id="bad")
        assert result == {"error": "Reminder not found"}

    async def test_no_user_id(self) -> None:
        from app.agents.tools.reminder_tool import get_reminder_tool

        result = await tool_coroutine(get_reminder_tool)(config=_cfg_no_user(), reminder_id="r1")
        assert result == {"error": "User ID is required to get reminder"}

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_service_error(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.get_reminder = AsyncMock(side_effect=RuntimeError("err"))

        from app.agents.tools.reminder_tool import get_reminder_tool

        result = await tool_coroutine(get_reminder_tool)(config=_cfg(), reminder_id="r1")
        assert "err" in result["error"]


# ---------------------------------------------------------------------------
# Tests: delete_reminder_tool
# ---------------------------------------------------------------------------


class TestDeleteReminderTool:
    @patch(f"{MODULE}.reminder_scheduler")
    async def test_happy_path(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.cancel_task = AsyncMock(return_value=True)

        from app.agents.tools.reminder_tool import delete_reminder_tool

        result = await tool_coroutine(delete_reminder_tool)(config=_cfg(), reminder_id="rem-1")
        assert result == {"status": "cancelled"}

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_cancel_failed(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.cancel_task = AsyncMock(return_value=False)

        from app.agents.tools.reminder_tool import delete_reminder_tool

        result = await tool_coroutine(delete_reminder_tool)(config=_cfg(), reminder_id="rem-1")
        assert result == {"error": "Failed to cancel reminder"}

    async def test_no_user_id(self) -> None:
        from app.agents.tools.reminder_tool import delete_reminder_tool

        result = await tool_coroutine(delete_reminder_tool)(config=_cfg_no_user(), reminder_id="r1")
        assert result == {"error": "User ID is required to delete reminder"}

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_service_error(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.cancel_task = AsyncMock(side_effect=RuntimeError("err"))

        from app.agents.tools.reminder_tool import delete_reminder_tool

        result = await tool_coroutine(delete_reminder_tool)(config=_cfg(), reminder_id="r1")
        assert "err" in result["error"]


# ---------------------------------------------------------------------------
# Tests: update_reminder_tool
# ---------------------------------------------------------------------------


class TestUpdateReminderTool:
    @patch(f"{MODULE}.reminder_scheduler")
    async def test_happy_path_repeat(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.update_reminder = AsyncMock(return_value=True)

        result = await tool_coroutine(update_reminder_tool)(
            config=_cfg(), reminder_id="rem-1", repeat="0 9 * * *"
        )
        assert result == {"status": "updated"}
        update = mock_scheduler.update_reminder.call_args[0][1]
        assert update.repeat == "0 9 * * *"
        # Only the field the caller touched is set — the repository update uses
        # exclude_unset, so anything else here would null out stored data.
        assert update.model_fields_set == {"repeat"}

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_update_with_stop_after_and_tz(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.update_reminder = AsyncMock(return_value=True)

        result = await tool_coroutine(update_reminder_tool)(
            config=_cfg(),
            reminder_id="rem-1",
            stop_after="2026-06-01 12:00:00",
            stop_after_timezone_offset="-08:00",
        )
        assert result == {"status": "updated"}
        update = mock_scheduler.update_reminder.call_args[0][1]
        assert update.stop_after == datetime(2026, 6, 1, 20, 0, tzinfo=UTC)

    @pytest.mark.regression
    @patch(f"{MODULE}.reminder_scheduler")
    async def test_a_reminder_moves_to_a_new_clock_time_at_home(
        self, mock_scheduler: MagicMock
    ) -> None:
        """The tool had no time to set, so GAIA deleted and recreated the reminder, or asked."""
        mock_scheduler.update_reminder = AsyncMock(return_value=True)

        result = await tool_coroutine(update_reminder_tool)(
            config=_cfg(), reminder_id="rem-1", scheduled_at="2099-01-02 16:45:00"
        )

        assert result == {"status": "updated"}
        update = mock_scheduler.update_reminder.call_args[0][1]
        assert update.model_dump(exclude_unset=True) == {
            "scheduled_at": datetime(2099, 1, 2, 11, 15, tzinfo=UTC),
            "status": ReminderStatus.SCHEDULED,
            "pause_reason": None,
        }

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_a_reminder_never_moves_into_the_past(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.update_reminder = AsyncMock(return_value=True)

        result = await tool_coroutine(update_reminder_tool)(
            config=_cfg(), reminder_id="rem-1", scheduled_at="2020-01-02 16:45:00"
        )

        assert result == {
            "error": "2020-01-02T16:45:00+05:30 has passed. Pick a time still to come."
        }
        mock_scheduler.update_reminder.assert_not_called()

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_a_time_in_another_zone_is_read_in_that_zone(
        self, mock_scheduler: MagicMock
    ) -> None:
        mock_scheduler.update_reminder = AsyncMock(return_value=True)

        await tool_coroutine(update_reminder_tool)(
            config=_cfg(),
            reminder_id="rem-1",
            scheduled_at="2099-01-02 16:45:00",
            timezone_offset="-08:00",
        )

        update = mock_scheduler.update_reminder.call_args[0][1]
        assert update.scheduled_at == datetime(2099, 1, 3, 0, 45, tzinfo=UTC)

    async def test_a_time_that_cannot_be_read_names_the_field(self) -> None:
        result = await tool_coroutine(update_reminder_tool)(
            config=_cfg(), reminder_id="rem-1", scheduled_at="at noon"
        )
        assert result["error"].startswith("Invalid scheduled_at format: at noon.")

    @time_machine.travel(datetime(2099, 1, 2, 11, 15, tzinfo=UTC), tick=False)
    @patch(f"{MODULE}.reminder_scheduler", MagicMock())
    async def test_this_very_moment_has_passed(self) -> None:
        result = await tool_coroutine(update_reminder_tool)(
            config=_cfg(), reminder_id="rem-1", scheduled_at="2099-01-02 16:45:00"
        )
        assert "has passed" in result["error"]

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_a_move_that_would_ring_twice_says_what_to_do_instead(
        self, mock_scheduler: MagicMock
    ) -> None:
        refused = errors.ReminderRingsTwiceError(
            message="Not moved: it repeats", fix="Send repeat alone."
        )
        mock_scheduler.update_reminder = AsyncMock(side_effect=refused)

        result = await tool_coroutine(update_reminder_tool)(
            config=_cfg(), reminder_id="rem-1", scheduled_at="2099-01-02 08:00:00"
        )

        assert result == {"error": "Not moved: it repeats. Send repeat alone."}

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_an_end_date_without_an_offset_is_home_time(
        self, mock_scheduler: MagicMock
    ) -> None:
        mock_scheduler.update_reminder = AsyncMock(return_value=True)

        await tool_coroutine(update_reminder_tool)(
            config=_cfg(), reminder_id="rem-1", stop_after="2099-06-01 12:00:00"
        )

        update = mock_scheduler.update_reminder.call_args[0][1]
        assert update.stop_after == datetime(2099, 6, 1, 6, 30, tzinfo=UTC)

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_update_failed(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.update_reminder = AsyncMock(return_value=False)

        result = await tool_coroutine(update_reminder_tool)(
            config=_cfg(), reminder_id="rem-1", max_occurrences=5
        )
        assert result == {"error": "Failed to update reminder"}

    async def test_no_user_id(self) -> None:
        result = await tool_coroutine(update_reminder_tool)(config=_cfg_no_user(), reminder_id="r1")
        assert result == {"error": "User ID is required to update reminder"}

    async def test_invalid_stop_after_format(self) -> None:
        result = await tool_coroutine(update_reminder_tool)(
            config=_cfg(), reminder_id="r1", stop_after="not-a-date"
        )
        assert "Invalid stop_after format" in result["error"]

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_service_error(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.update_reminder = AsyncMock(side_effect=RuntimeError("err"))

        result = await tool_coroutine(update_reminder_tool)(
            config=_cfg(), reminder_id="r1", repeat="0 9 * * *"
        )
        assert "err" in result["error"]

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_update_with_payload(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.update_reminder = AsyncMock(return_value=True)

        result = await tool_coroutine(update_reminder_tool)(
            config=_cfg(),
            reminder_id="rem-1",
            payload={"title": "New title", "body": "New body"},
        )
        assert result == {"status": "updated"}
        update = mock_scheduler.update_reminder.call_args[0][1]
        assert update.payload == StaticReminderPayload(title="New title", body="New body")

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_update_with_incomplete_payload_rejected(self, mock_scheduler: MagicMock) -> None:
        """A payload missing body never reaches the scheduler — StaticReminderPayload requires both fields, and the reminder document would be unreadable without it."""
        mock_scheduler.update_reminder = AsyncMock(return_value=True)

        result = await cast(Any, update_reminder_tool).coroutine(
            config=_cfg(), reminder_id="rem-1", payload={"title": "New title"}
        )
        assert "body" in result["error"]
        mock_scheduler.update_reminder.assert_not_called()


# ---------------------------------------------------------------------------
# Tests: the recurring-schedule rule at both tool entry points
# ---------------------------------------------------------------------------

_SCHEDULE_SUGGESTION = (
    "Tell the user in plain words, then offer an hourly schedule ('0 * * * *') "
    "or a one-off reminder instead."
)
_REFUSED_SCHEDULES = [
    ("* * * * *", "too_frequent", "Schedules can repeat at most once an hour."),
    ("*/5 * * * *", "too_frequent", "Schedules can repeat at most once an hour."),
    ("0 6 30 * * *", "wrong_field_count", "Use 5 fields: minute hour day month weekday."),
]


class TestRecurringScheduleRule:
    @pytest.mark.regression
    @pytest.mark.parametrize(("repeat", "reason", "message"), _REFUSED_SCHEDULES)
    @patch(f"{MODULE}.reminder_scheduler")
    async def test_update_tool_refuses_the_schedule_with_a_structured_error(
        self, mock_scheduler: MagicMock, repeat: str, reason: str, message: str
    ) -> None:
        mock_scheduler.update_reminder = AsyncMock(return_value=True)

        with patch(f"{MODULE}.log") as mock_log:
            result = await cast(Any, update_reminder_tool).coroutine(
                config=_cfg(), reminder_id="rem-1", repeat=repeat
            )

        assert result == {
            "error": message,
            "error_code": "invalid_schedule",
            "reason": reason,
            "suggestion": _SCHEDULE_SUGGESTION,
        }
        mock_log.warning.assert_called_once_with(
            f"{LogTag.TOOL} Reminder schedule refused", schedule_rejection=reason
        )
        mock_scheduler.update_reminder.assert_not_called()

    @pytest.mark.regression
    @pytest.mark.parametrize(("repeat", "reason", "message"), _REFUSED_SCHEDULES)
    @patch(f"{MODULE}.reminder_scheduler")
    async def test_create_tool_refuses_the_schedule_with_a_structured_error(
        self, mock_scheduler: MagicMock, repeat: str, reason: str, message: str
    ) -> None:
        mock_scheduler.create_reminder = AsyncMock(
            return_value=ReminderCreation(reminder_id="rem-1", created=True)
        )

        from app.agents.tools.reminder_tool import create_reminder_tool

        with patch(f"{MODULE}.log") as mock_log:
            result = await cast(Any, create_reminder_tool).coroutine(
                config=_cfg(),
                payload=StaticReminderPayload(title="Stretch", body="Now"),
                repeat=repeat,
            )

        assert result == {
            "error": message,
            "error_code": "invalid_schedule",
            "reason": reason,
            "suggestion": _SCHEDULE_SUGGESTION,
        }
        mock_log.warning.assert_called_once_with(
            f"{LogTag.TOOL} Reminder schedule refused", schedule_rejection=reason
        )
        mock_scheduler.create_reminder.assert_not_called()

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_a_one_shot_a_minute_out_is_still_created(
        self, mock_scheduler: MagicMock
    ) -> None:
        mock_scheduler.create_reminder = AsyncMock(
            return_value=ReminderCreation(reminder_id="rem-1", created=True)
        )

        from app.agents.tools.reminder_tool import create_reminder_tool

        result = await cast(Any, create_reminder_tool).coroutine(
            config=_cfg(), payload=StaticReminderPayload(title="Tea", body="Now"), delay_seconds=60
        )

        assert result == "Reminder created successfully"
        request = mock_scheduler.create_reminder.call_args[0][0]
        assert request.repeat is None


# ---------------------------------------------------------------------------
# Tests: search_reminders_tool
# ---------------------------------------------------------------------------


class TestSearchRemindersTool:
    @patch(f"{MODULE}.reminder_scheduler")
    async def test_happy_path(self, mock_scheduler: MagicMock) -> None:
        r1 = _reminder_mock(id="r1", payload={"title": "Meeting", "body": "Standup"})
        r2 = _reminder_mock(id="r2", payload={"title": "Gym", "body": "Workout"})
        mock_scheduler.list_user_reminders = AsyncMock(return_value=[r1, r2])

        from app.agents.tools.reminder_tool import search_reminders_tool

        result = await tool_coroutine(search_reminders_tool)(config=_cfg(), query="Meeting")
        # Only r1 should match
        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0]["id"] == "r1"

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_no_match(self, mock_scheduler: MagicMock) -> None:
        r1 = _reminder_mock(id="r1", payload={"title": "Gym", "body": "Workout"})
        mock_scheduler.list_user_reminders = AsyncMock(return_value=[r1])

        from app.agents.tools.reminder_tool import search_reminders_tool

        result = await tool_coroutine(search_reminders_tool)(config=_cfg(), query="ZZZ_NONEXISTENT")
        assert result == []

    async def test_no_user_id(self) -> None:
        from app.agents.tools.reminder_tool import search_reminders_tool

        result = await tool_coroutine(search_reminders_tool)(config=_cfg_no_user(), query="X")
        assert result == {"error": "User ID is required to search reminders"}

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_service_error(self, mock_scheduler: MagicMock) -> None:
        mock_scheduler.list_user_reminders = AsyncMock(side_effect=RuntimeError("err"))

        from app.agents.tools.reminder_tool import search_reminders_tool

        result = await tool_coroutine(search_reminders_tool)(config=_cfg(), query="X")
        assert "err" in result["error"]

    @patch(f"{MODULE}.reminder_scheduler")
    async def test_case_insensitive_search(self, mock_scheduler: MagicMock) -> None:
        r1 = _reminder_mock(id="r1", payload={"title": "MEETING", "body": "standup"})
        mock_scheduler.list_user_reminders = AsyncMock(return_value=[r1])

        from app.agents.tools.reminder_tool import search_reminders_tool

        result = await tool_coroutine(search_reminders_tool)(config=_cfg(), query="meeting")
        assert len(result) == 1
