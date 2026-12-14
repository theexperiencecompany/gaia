from pydantic import ValidationError
import pytest

from app.models.calendar_models import EventCreateRequest
from app.models.reminder_models import (
    CreateReminderRequest,
    CreateReminderToolRequest,
    StaticReminderPayload,
)
from app.models.todo_models import TodoDocument, TodoUpdate
from app.models.user_models import OnboardingRequest, UserUpdate
from app.models.workflow_models import TriggerConfig, TriggerType

BAD = "Mars/Olympus"
PAYLOAD = StaticReminderPayload(title="t", body="b")


def _schedule(timezone: str | None) -> TriggerConfig:
    return TriggerConfig(type=TriggerType.SCHEDULE, cron_expression="0 9 * * *", timezone=timezone)


@pytest.mark.parametrize("zone", ["Asia/Kolkata", "UTC", "+05:30", None])
def test_a_trigger_timezone_that_names_a_zone_is_accepted(zone: str | None) -> None:
    assert _schedule(zone).timezone == zone


def test_a_trigger_timezone_naming_no_zone_is_refused() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        _schedule(BAD)


def test_a_todo_due_date_timezone_naming_no_zone_is_refused() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        TodoUpdate(due_date_timezone=BAD)
    with pytest.raises(ValidationError, match="timezone"):
        TodoDocument(user_id="6ac74a19fa5dfaf1f5770471", title="t", due_date_timezone=BAD)


def test_a_schedule_never_runs_in_utc_because_its_zone_was_unreadable() -> None:
    with pytest.raises(ValueError, match="timezone"):
        _schedule("Asia/Kolkata").calculate_next_run(user_timezone=BAD)


def test_a_valid_timezone_is_stored_in_its_canonical_form() -> None:
    assert _schedule(" Asia/Kolkata ").timezone == "Asia/Kolkata"
    assert _schedule("utc").timezone == "UTC"


def test_a_reminder_timezone_naming_no_zone_is_refused_not_stored_as_utc() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        CreateReminderRequest(payload=PAYLOAD, timezone=BAD)


@pytest.mark.parametrize("field", ["timezone_offset", "stop_after_timezone_offset"])
def test_a_reminder_offset_out_of_range_is_refused_not_run_in_utc(field: str) -> None:
    with pytest.raises(ValidationError, match="timezone"):
        CreateReminderToolRequest.model_validate(
            {"payload": PAYLOAD, "home_timezone": "Asia/Kolkata", field: "+24:00"}
        )


def test_a_reminder_home_timezone_naming_no_zone_is_refused() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        CreateReminderToolRequest.model_validate({"payload": PAYLOAD, "home_timezone": BAD})


def test_a_user_profile_timezone_naming_no_zone_is_refused() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        UserUpdate(timezone=BAD)
    with pytest.raises(ValidationError, match="timezone"):
        OnboardingRequest(profession="Engineer", timezone=" ")


def test_a_calendar_event_timezone_naming_no_zone_is_refused() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        EventCreateRequest(
            summary="s", start="2026-03-04T10:00:00", end="2026-03-04T11:00:00", timezone=BAD
        )
