from pydantic import ValidationError
import pytest

from app.constants.tasks import TriggerKind, TriggerSetter
from app.models.calendar_models import EventCreateRequest
from app.models.task_models import TaskTriggerDocument
from app.models.user_models import OnboardingRequest, UserUpdate

BAD = "Mars/Olympus"


def _schedule(timezone: str | None) -> TaskTriggerDocument:
    return TaskTriggerDocument(
        id="g1",
        user_id="u1",
        task_id="t1",
        kind=TriggerKind.SCHEDULE,
        set_by=TriggerSetter.USER,
        cron="0 9 * * *",
        timezone=timezone,
    )


@pytest.mark.parametrize("zone", ["Asia/Kolkata", "UTC", "+05:30", None])
def test_a_trigger_timezone_that_names_a_zone_is_accepted(zone: str | None) -> None:
    assert _schedule(zone).timezone == zone


def test_a_trigger_timezone_naming_no_zone_is_refused() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        _schedule(BAD)


def test_a_valid_timezone_is_stored_in_its_canonical_form() -> None:
    assert _schedule(" Asia/Kolkata ").timezone == "Asia/Kolkata"
    assert _schedule("utc").timezone == "UTC"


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
