"""The tasks GAIA sets up when Google Calendar connects; their runs are services/tasks/jobs/meetings."""

from app.constants.integrations import GOOGLE_CALENDAR_INTEGRATION_ID
from app.constants.meetings import (
    MEETING_PREP_BODY,
    MEETING_PREP_KEY,
    MEETING_REMINDER_BODY,
    MEETING_REMINDER_KEY,
)
from app.constants.tasks import TaskAssignee, TaskDelivery
from app.models.trigger_configs import CalendarEventStartingSoonConfig
from app.schemas.tasks import EventTriggerInput, TaskCreateRequest
from app.services.system_workflows.behaviour import SystemTask


def _before_a_meeting(
    key: str, title: str, description: str, body: str, *, minutes: int
) -> SystemTask:
    return SystemTask(
        key=key,
        description=description,
        request=TaskCreateRequest(
            title=title,
            body=body,
            assignee=TaskAssignee.GAIA,
            # Only useful before the meeting starts.
            delivery=TaskDelivery.NOW,
            app_ids=[GOOGLE_CALENDAR_INTEGRATION_ID],
            triggers=[
                EventTriggerInput(
                    trigger_name="calendar_event_starting_soon",
                    config=CalendarEventStartingSoonConfig(
                        calendar_ids=["all"], minutes_before_start=minutes, include_all_day=False
                    ).model_dump(),
                )
            ],
        ),
    )


CALENDAR_SYSTEM_TASKS: tuple[SystemTask, ...] = (
    _before_a_meeting(
        MEETING_PREP_KEY,
        "Meeting Briefing",
        "Researches attendees and prepares a briefing 60 minutes before each meeting.",
        MEETING_PREP_BODY,
        minutes=60,
    ),
    _before_a_meeting(
        MEETING_REMINDER_KEY,
        "Meeting Reminder",
        "A heads-up 10 minutes before any event with the join link.",
        MEETING_REMINDER_BODY,
        minutes=10,
    ),
)
