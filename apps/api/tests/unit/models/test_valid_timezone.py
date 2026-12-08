from pydantic import ValidationError
import pytest

from app.models.todo_models import TodoDocument, TodoUpdate
from app.models.workflow_models import TriggerConfig, TriggerType

BAD = "Mars/Olympus"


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
