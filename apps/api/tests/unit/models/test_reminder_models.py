"""Unit tests for reminder Pydantic models."""

from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import ValidationError
import pytest
import time_machine

from app.models.reminder_models import (
    AgentType,
    CreateReminderRequest,
    CreateReminderToolRequest,
    ReminderModel,
    ReminderResponse,
    ReminderStatus,
    StaticReminderPayload,
    UpdateReminderRequest,
)
from app.models.scheduler_models import ScheduledTaskStatus

# ---------------------------------------------------------------------------
# AgentType enum
# ---------------------------------------------------------------------------


class TestAgentType:
    def test_static_value(self):
        assert AgentType.STATIC == "static"
        assert AgentType.STATIC.value == "static"

    def test_is_str_enum(self):
        assert isinstance(AgentType.STATIC, str)


# ---------------------------------------------------------------------------
# ReminderStatus alias
# ---------------------------------------------------------------------------


class TestReminderStatus:
    def test_alias_is_scheduled_task_status(self):
        assert ReminderStatus is ScheduledTaskStatus

    @pytest.mark.parametrize(
        "status",
        ["scheduled", "executing", "completed", "failed", "cancelled", "paused"],
    )
    def test_all_values(self, status):
        assert ReminderStatus(status).value == status


# ---------------------------------------------------------------------------
# StaticReminderPayload
# ---------------------------------------------------------------------------


class TestStaticReminderPayload:
    def test_valid(self):
        m = StaticReminderPayload(title="Title", body="Body text")
        assert m.title == "Title"
        assert m.body == "Body text"

    def test_missing_title(self):
        with pytest.raises(ValidationError):
            StaticReminderPayload(body="Body")

    def test_missing_body(self):
        with pytest.raises(ValidationError):
            StaticReminderPayload(title="Title")

    def test_missing_both(self):
        with pytest.raises(ValidationError):
            StaticReminderPayload()


# ---------------------------------------------------------------------------
# ReminderModel
# ---------------------------------------------------------------------------


class TestReminderModel:
    def _base_data(self, **overrides) -> dict:
        data: dict[str, Any] = {
            "user_id": "user1",
            "agent": "static",
            "scheduled_at": datetime.now(UTC) + timedelta(hours=1),
            "payload": {"title": "Test", "body": "Body"},
        }
        data.update(overrides)
        return data

    def test_valid_minimal(self):
        m = ReminderModel(**self._base_data())
        assert m.user_id == "user1"
        assert m.agent == AgentType.STATIC
        assert m.occurrence_count == 0
        assert m.status == ScheduledTaskStatus.SCHEDULED
        # the six-month default is resolved on CreateReminderRequest at creation, not
        # invented on every read of a stored document that lacks one
        assert m.stop_after is None

    def test_payload_as_static_reminder(self):
        m = ReminderModel(**self._base_data())
        assert m.payload.title == "Test"

    def test_a_payload_without_title_and_body_is_refused(self):
        with pytest.raises(ValidationError):
            ReminderModel(**self._base_data(payload={"custom_key": "custom_value"}))

    def test_naive_scheduled_at_becomes_utc(self):
        naive_dt = datetime(2030, 1, 1, 12, 0, 0)
        m = ReminderModel(**self._base_data(scheduled_at=naive_dt))
        assert m.scheduled_at.tzinfo is not None

    def test_id_from_alias(self):
        m = ReminderModel(**self._base_data(_id="rem123"))
        assert m.id == "rem123"


# ---------------------------------------------------------------------------
# CreateReminderRequest
# ---------------------------------------------------------------------------


class TestCreateReminderRequest:
    def _future_dt(self, hours: int = 1) -> datetime:
        return datetime.now(UTC) + timedelta(hours=hours)

    def test_valid_minimal(self):
        m = CreateReminderRequest(
            agent="static",
            payload=StaticReminderPayload(title="T", body="B"),
        )
        assert m.agent == AgentType.STATIC
        assert m.repeat is None
        assert m.scheduled_at is None

    def test_valid_with_scheduled_at(self):
        future = self._future_dt()
        m = CreateReminderRequest(
            agent="static",
            payload=StaticReminderPayload(title="T", body="B"),
            scheduled_at=future,
        )
        assert m.scheduled_at is not None

    def test_scheduled_at_in_past_raises(self):
        past = datetime.now(UTC) - timedelta(hours=1)
        with pytest.raises(ValidationError, match="must be in the future"):
            CreateReminderRequest(
                agent="static",
                payload=StaticReminderPayload(title="T", body="B"),
                scheduled_at=past,
            )

    def test_naive_scheduled_at_becomes_utc(self):
        # A naive datetime far in the future
        future_naive = datetime(2030, 6, 15, 12, 0, 0)
        m = CreateReminderRequest(
            agent="static",
            payload=StaticReminderPayload(title="T", body="B"),
            scheduled_at=future_naive,
        )
        assert m.scheduled_at.tzinfo is not None

    def test_valid_cron_repeat(self):
        m = CreateReminderRequest(
            agent="static",
            payload=StaticReminderPayload(title="T", body="B"),
            repeat="0 9 * * *",
        )
        assert m.repeat == "0 9 * * *"

    def test_invalid_cron_repeat(self):
        with pytest.raises(ValidationError, match="Use 5 fields: minute hour day month weekday."):
            CreateReminderRequest(
                agent="static",
                payload=StaticReminderPayload(title="T", body="B"),
                repeat="bad-cron",
            )

    def test_max_occurrences_valid(self):
        m = CreateReminderRequest(
            agent="static",
            payload=StaticReminderPayload(title="T", body="B"),
            max_occurrences=5,
        )
        assert m.max_occurrences == 5

    @pytest.mark.parametrize("val", [0, -1, -100])
    def test_max_occurrences_invalid(self, val):
        with pytest.raises(ValidationError, match="max_occurrences must be greater"):
            CreateReminderRequest(
                agent="static",
                payload=StaticReminderPayload(title="T", body="B"),
                max_occurrences=val,
            )

    def test_stop_after_in_past_raises(self):
        past = datetime.now(UTC) - timedelta(hours=1)
        with pytest.raises(ValidationError, match="stop_after must be in the future"):
            CreateReminderRequest(
                agent="static",
                payload=StaticReminderPayload(title="T", body="B"),
                stop_after=past,
            )

    def test_stop_after_valid(self):
        future = self._future_dt(hours=24)
        m = CreateReminderRequest(
            agent="static",
            payload=StaticReminderPayload(title="T", body="B"),
            stop_after=future,
        )
        assert m.stop_after is not None

    def test_serializer_datetime_to_iso(self):
        future = self._future_dt()
        m = CreateReminderRequest(
            agent="static",
            payload=StaticReminderPayload(title="T", body="B"),
            scheduled_at=future,
        )
        data = m.model_dump(mode="json")
        assert isinstance(data["scheduled_at"], str)

    def test_serializer_none_stays_none(self):
        m = CreateReminderRequest(
            agent="static",
            payload=StaticReminderPayload(title="T", body="B"),
        )
        data = m.model_dump()
        assert data["scheduled_at"] is None
        assert data["timezone"] is None


# ---------------------------------------------------------------------------
# CreateReminderToolRequest
# ---------------------------------------------------------------------------


class TestCreateReminderToolRequest:
    def _base_data(self, **overrides) -> dict:
        data: dict[str, Any] = {
            "payload": {"title": "Reminder", "body": "Don't forget"},
            "home_timezone": "Asia/Kolkata",
        }
        data.update(overrides)
        return data

    def test_valid_minimal(self):
        m = CreateReminderToolRequest(**self._base_data())
        assert m.agent == AgentType.STATIC  # default
        assert m.repeat is None
        assert m.scheduled_at is None

    def test_valid_with_scheduled_at(self):
        m = CreateReminderToolRequest(**self._base_data(scheduled_at="2030-06-15 09:00:00"))
        assert m.scheduled_at == "2030-06-15 09:00:00"

    def test_invalid_cron_repeat(self):
        with pytest.raises(ValidationError, match="Use 5 fields: minute hour day month weekday."):
            CreateReminderToolRequest(**self._base_data(repeat="bad-cron"))

    def test_valid_cron_repeat(self):
        m = CreateReminderToolRequest(**self._base_data(repeat="0 */2 * * *"))
        assert m.repeat == "0 */2 * * *"

    @pytest.mark.parametrize("val", [0, -1])
    def test_max_occurrences_invalid(self, val):
        with pytest.raises(ValidationError, match="max_occurrences must be greater"):
            CreateReminderToolRequest(**self._base_data(max_occurrences=val))

    @pytest.mark.parametrize("offset", ["+05:30", "-08:00", "+00:00"])
    def test_valid_timezone_offsets(self, offset):
        m = CreateReminderToolRequest(**self._base_data(timezone_offset=offset))
        assert m.timezone_offset == offset

    @pytest.mark.parametrize("offset", ["5:30", "UTC", "+5", "05:30", "abc"])
    def test_invalid_timezone_offsets(self, offset):
        with pytest.raises(ValidationError, match="Timezone offset must be"):
            CreateReminderToolRequest(**self._base_data(timezone_offset=offset))

    @pytest.mark.parametrize("offset", ["+05:30", "-08:00", "+00:00"])
    def test_valid_stop_after_timezone_offsets(self, offset):
        m = CreateReminderToolRequest(**self._base_data(stop_after_timezone_offset=offset))
        assert m.stop_after_timezone_offset == offset

    @pytest.mark.parametrize("offset", ["5:30", "UTC"])
    def test_invalid_stop_after_timezone_offsets(self, offset):
        with pytest.raises(ValidationError, match="Timezone offset must be"):
            CreateReminderToolRequest(**self._base_data(stop_after_timezone_offset=offset))


# ---------------------------------------------------------------------------
# CreateReminderToolRequest.to_create_reminder_request
# ---------------------------------------------------------------------------


class TestCreateReminderToolRequestConversion:
    def _base_data(self, **overrides) -> dict:
        data: dict[str, Any] = {
            "payload": {"title": "Reminder", "body": "Don't forget"},
            "home_timezone": "Asia/Kolkata",
        }
        data.update(overrides)
        return data

    def test_basic_conversion_no_schedule(self):
        """The agent's path passes stop_after=None explicitly; it still gets the six-month cutoff."""
        now = datetime.now(UTC)
        with time_machine.travel(now, tick=False):
            result = CreateReminderToolRequest(**self._base_data()).to_create_reminder_request()
        assert isinstance(result, CreateReminderRequest)
        assert result.scheduled_at is None
        assert result.stop_after == now + timedelta(days=180)

    def test_source_conversation_id_is_threaded_through(self):
        # The originating chat captured at the tool boundary must survive the
        # conversion to the service request, or the fire-time delivery has no
        # chat to deliver back into.
        m = CreateReminderToolRequest(**self._base_data(source_conversation_id="conv-99"))
        result = m.to_create_reminder_request()
        assert result.source_conversation_id == "conv-99"

    def test_conversion_with_scheduled_at_home_tz(self):
        m = CreateReminderToolRequest(**self._base_data(scheduled_at="2030-06-15 09:00:00"))
        result = m.to_create_reminder_request()
        assert result.scheduled_at is not None
        assert result.scheduled_at.tzinfo is not None
        # No explicit offset -> interpreted in the home zone (Asia/Kolkata, +05:30).
        assert result.scheduled_at.utcoffset() == timedelta(hours=5, minutes=30)

    def test_conversion_with_explicit_tz_offset(self):
        m = CreateReminderToolRequest(
            **self._base_data(
                scheduled_at="2030-06-15 09:00:00",
                timezone_offset="-08:00",
            )
        )
        result = m.to_create_reminder_request()
        assert result.scheduled_at is not None
        offset = result.scheduled_at.utcoffset()
        assert offset == timedelta(hours=-8)

    def test_conversion_with_stop_after_home_tz(self):
        m = CreateReminderToolRequest(**self._base_data(stop_after="2030-12-31 23:59:59"))
        result = m.to_create_reminder_request()
        assert result.stop_after is not None
        assert result.stop_after.tzinfo is not None
        # No explicit offset -> interpreted in the home zone (Asia/Kolkata, +05:30).
        assert result.stop_after.utcoffset() == timedelta(hours=5, minutes=30)

    def test_conversion_with_stop_after_explicit_tz(self):
        m = CreateReminderToolRequest(
            **self._base_data(
                stop_after="2030-12-31 23:59:59",
                stop_after_timezone_offset="+03:00",
            )
        )
        result = m.to_create_reminder_request()
        offset = result.stop_after.utcoffset()
        assert offset == timedelta(hours=3)

    def test_conversion_preserves_all_fields(self):
        m = CreateReminderToolRequest(
            **self._base_data(
                repeat="0 9 * * *",
                max_occurrences=10,
            )
        )
        result = m.to_create_reminder_request()
        assert result.repeat == "0 9 * * *"
        assert result.max_occurrences == 10
        assert result.agent == AgentType.STATIC
        assert result.timezone is not None

    def test_conversion_invalid_scheduled_at_format(self):
        m = CreateReminderToolRequest(**self._base_data(scheduled_at="not-a-datetime"))
        with pytest.raises(ValueError, match="Invalid scheduled_at format"):
            m.to_create_reminder_request()

    def test_conversion_invalid_stop_after_format(self):
        m = CreateReminderToolRequest(**self._base_data(stop_after="not-a-datetime"))
        with pytest.raises(ValueError, match="Invalid stop_after format"):
            m.to_create_reminder_request()

    def test_conversion_no_home_timezone_utc_fallback(self):
        """When no home_timezone is provided, absolute clock times fall back to UTC."""
        m = CreateReminderToolRequest(
            payload=StaticReminderPayload(title="T", body="B"),
            scheduled_at="2030-06-15 09:00:00",
        )
        result = m.to_create_reminder_request()
        assert result.scheduled_at is not None
        assert result.scheduled_at.tzinfo == UTC

    def test_conversion_delay_seconds_uses_server_now(self):
        """A relative delay computes now (server) + delay_seconds, tz-aware in the future."""
        before = datetime.now(UTC)
        m = CreateReminderToolRequest(**self._base_data(delay_seconds=60))
        result = m.to_create_reminder_request()
        after = datetime.now(UTC)

        assert result.scheduled_at is not None
        assert result.scheduled_at.tzinfo is not None
        # ~now + 60s, allowing for the elapsed wall-clock during the call.
        assert (
            before + timedelta(seconds=60) <= result.scheduled_at <= after + timedelta(seconds=60)
        )


# ---------------------------------------------------------------------------
# UpdateReminderRequest
# ---------------------------------------------------------------------------


class TestUpdateReminderRequest:
    def test_valid_empty(self):
        m = UpdateReminderRequest()
        assert m.agent is None
        assert m.repeat is None
        assert m.status is None

    def test_valid_with_fields(self):
        future = datetime.now(UTC) + timedelta(days=30)
        m = UpdateReminderRequest(
            agent="static",
            repeat="0 9 * * 1",
            scheduled_at=future,
            status=ReminderStatus.PAUSED,
            max_occurrences=5,
            stop_after=future,
            payload=StaticReminderPayload(title="T", body="B"),
        )
        assert m.agent == AgentType.STATIC
        assert m.status == ReminderStatus.PAUSED

    def test_invalid_cron_repeat(self):
        with pytest.raises(ValidationError, match="Use 5 fields: minute hour day month weekday."):
            UpdateReminderRequest(repeat="bad-cron")

    @pytest.mark.parametrize("val", [0, -1])
    def test_max_occurrences_invalid(self, val):
        with pytest.raises(ValidationError, match="max_occurrences must be greater"):
            UpdateReminderRequest(max_occurrences=val)

    def test_stop_after_in_past_raises(self):
        past = datetime.now(UTC) - timedelta(hours=1)
        with pytest.raises(ValidationError, match="stop_after must be in the future"):
            UpdateReminderRequest(stop_after=past)

    def test_naive_scheduled_at_becomes_utc(self):
        future_naive = datetime(2030, 6, 15, 12, 0, 0)
        m = UpdateReminderRequest(scheduled_at=future_naive)
        assert m.scheduled_at.tzinfo is not None

    def test_naive_stop_after_becomes_utc(self):
        future_naive = datetime(2030, 6, 15, 12, 0, 0)
        m = UpdateReminderRequest(stop_after=future_naive)
        assert m.stop_after.tzinfo is not None

    def test_serializer_datetime_to_iso(self):
        future = datetime.now(UTC) + timedelta(days=30)
        m = UpdateReminderRequest(scheduled_at=future, stop_after=future)
        data = m.model_dump(mode="json")
        assert isinstance(data["scheduled_at"], str)
        assert isinstance(data["stop_after"], str)

    def test_serializer_none_stays_none(self):
        m = UpdateReminderRequest()
        data = m.model_dump()
        assert data["scheduled_at"] is None
        assert data["stop_after"] is None


# ---------------------------------------------------------------------------
# ReminderResponse
# ---------------------------------------------------------------------------


class TestReminderResponse:
    def _base_data(self, **overrides) -> dict:
        now = datetime.now(UTC)
        data: dict[str, Any] = {
            "id": "rem1",
            "user_id": "user1",
            "agent": "static",
            "scheduled_at": now + timedelta(hours=1),
            "status": "scheduled",
            "occurrence_count": 0,
            "payload": {"title": "T", "body": "B"},
            "created_at": now,
            "updated_at": now,
        }
        data.update(overrides)
        return data

    def test_valid_minimal(self):
        m = ReminderResponse(**self._base_data())
        assert m.id == "rem1"
        assert m.agent == AgentType.STATIC
        assert m.status == ReminderStatus.SCHEDULED
        assert m.occurrence_count == 0
        assert m.repeat is None
        assert m.max_occurrences is None
        assert m.stop_after is None

    def test_valid_full(self):
        future = datetime.now(UTC) + timedelta(days=30)
        m = ReminderResponse(
            **self._base_data(
                repeat="0 9 * * *",
                max_occurrences=10,
                stop_after=future,
                occurrence_count=3,
            )
        )
        assert m.repeat == "0 9 * * *"
        assert m.max_occurrences == 10
        assert m.occurrence_count == 3

    def test_payload_as_static(self):
        m = ReminderResponse(**self._base_data())
        assert m.payload.title == "T"

    def test_a_payload_without_title_and_body_is_refused(self):
        with pytest.raises(ValidationError):
            ReminderResponse(**self._base_data(payload={"custom": "value"}))

    def test_serializer_outputs_iso_strings(self):
        m = ReminderResponse(**self._base_data())
        data = m.model_dump()
        assert isinstance(data["scheduled_at"], str)
        assert isinstance(data["created_at"], str)
        assert isinstance(data["updated_at"], str)

    def test_serializer_none_stop_after(self):
        m = ReminderResponse(**self._base_data())
        data = m.model_dump()
        assert data["stop_after"] is None

    @pytest.mark.parametrize(
        "status",
        ["scheduled", "executing", "completed", "failed", "cancelled", "paused"],
    )
    def test_all_statuses(self, status):
        m = ReminderResponse(**self._base_data(status=status))
        assert m.status.value == status
