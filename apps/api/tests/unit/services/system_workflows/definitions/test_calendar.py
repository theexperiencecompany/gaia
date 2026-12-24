"""The tasks a connected calendar brings: before each meeting, a briefing and then a short heads-up."""

from __future__ import annotations

import pytest

from app.constants.meetings import (
    MEETING_PREP_BODY,
    MEETING_PREP_KEY,
    MEETING_REMINDER_BODY,
    MEETING_REMINDER_KEY,
)
from app.constants.tasks import TaskAssignee, TaskDelivery
from app.schemas.tasks import EventTriggerInput
from app.services.system_workflows.behaviour import SystemTask
from app.services.system_workflows.definitions import SYSTEM_TASKS_BY_INTEGRATION
from app.services.workflow.trigger_service import build_trigger_config
from tests.helpers import built_again

pytestmark = pytest.mark.unit


@pytest.fixture
def made() -> tuple[SystemTask, ...]:
    """Return the definitions, built by this test."""
    built: tuple[SystemTask, ...] = built_again(
        "app.services.system_workflows.definitions.calendar"
    ).CALENDAR_SYSTEM_TASKS
    return built


def test_connecting_a_calendar_brings_a_briefing_and_a_reminder(
    made: tuple[SystemTask, ...],
) -> None:
    assert [(task.key, task.request.title, task.request.body) for task in made] == [
        (MEETING_PREP_KEY, "Meeting Briefing", MEETING_PREP_BODY),
        (MEETING_REMINDER_KEY, "Meeting Reminder", MEETING_REMINDER_BODY),
    ]
    assert SYSTEM_TASKS_BY_INTEGRATION["googlecalendar"] == made


def test_each_starts_its_minutes_before_any_meeting(made: tuple[SystemTask, ...]) -> None:
    for task, minutes in zip(made, (60, 10), strict=True):
        [trigger] = task.request.triggers
        assert isinstance(trigger, EventTriggerInput)
        config = build_trigger_config(trigger.trigger_name, trigger.config).trigger_data
        assert config is not None
        assert config.model_dump() == {
            "trigger_name": "calendar_event_starting_soon",
            "calendar_ids": ["all"],
            "minutes_before_start": minutes,
            "include_all_day": False,
        }
        assert f"{minutes} minutes before" in task.description


def test_each_is_gaias_and_told_at_once_for_it_is_no_use_after_the_meeting(
    made: tuple[SystemTask, ...],
) -> None:
    for task in made:
        request = task.request
        assert (request.assignee, request.delivery) == (TaskAssignee.GAIA, TaskDelivery.NOW)
        assert request.app_ids == ["googlecalendar"]
