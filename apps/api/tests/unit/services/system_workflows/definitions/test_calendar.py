"""The tasks a connected calendar brings: before each meeting, a briefing and then a short heads-up."""

from __future__ import annotations

import pytest

from app.constants.tasks import TaskDelivery
from app.schemas.tasks import EventTriggerInput
from app.services.system_workflows.behaviour import SystemTask
from app.services.system_workflows.definitions import SYSTEM_TASKS_BY_INTEGRATION
from app.services.workflow.trigger_service import build_trigger_config

PREP, REMINDER = SYSTEM_TASKS_BY_INTEGRATION["googlecalendar"]


@pytest.mark.unit
class TestCalendarTasks:
    @pytest.mark.parametrize(("made", "minutes"), [(PREP, 60), (REMINDER, 10)])
    def test_each_starts_its_minutes_before_any_meeting(
        self, made: SystemTask, minutes: int
    ) -> None:
        [trigger] = made.request.triggers
        assert isinstance(trigger, EventTriggerInput)
        config = build_trigger_config(trigger.trigger_name, trigger.config).trigger_data
        assert config is not None
        assert config.model_dump() == {
            "trigger_name": "calendar_event_starting_soon",
            "calendar_ids": ["all"],
            "minutes_before_start": minutes,
            "include_all_day": False,
        }
        assert f"{minutes} minutes before" in made.description

    @pytest.mark.parametrize("made", [PREP, REMINDER], ids=lambda made: made.key)
    def test_each_is_told_at_once_for_it_is_no_use_after_the_meeting(
        self, made: SystemTask
    ) -> None:
        assert made.request.delivery is TaskDelivery.NOW
        assert made.request.app_ids == ["googlecalendar"]

    def test_the_reminder_asks_for_a_heads_up_rather_than_a_briefing(self) -> None:
        """The other task is the briefing; this one must stay short or it repeats it."""
        assert REMINDER.request.body is not None
        assert "This is just a heads-up, not a full briefing." in REMINDER.request.body
