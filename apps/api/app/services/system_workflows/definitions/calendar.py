"""The tasks GAIA sets up when Google Calendar connects, and the recipe each one ships with.

A recipe is the playbook stored beside the task when it is made, so its first run replays
instead of reasoning the work out.
"""

from collections.abc import Callable

from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.integrations import GOOGLE_CALENDAR_INTEGRATION_ID
from app.constants.tasks import TaskAssignee
from app.models.playbook_models import AskSlot, ForEachStep, PlaybookBody, ToolStep
from app.models.trigger_configs import CalendarEventStartingSoonConfig
from app.schemas.tasks import EventTriggerInput, TaskCreateRequest
from app.services.system_workflows.behaviour import SystemTask


def _before_a_meeting(
    key: str, title: str, description: str, body: str, *, minutes: int
) -> SystemTask:
    """Make a task told at once, as every task is by default: it is no use after the meeting."""
    return SystemTask(
        key=key,
        description=description,
        request=TaskCreateRequest(
            title=title,
            body=body,
            assignee=TaskAssignee.GAIA,
            app_ids=[GOOGLE_CALENDAR_INTEGRATION_ID],
            triggers=[
                EventTriggerInput(
                    trigger_name="calendar_event_starting_soon",
                    config=CalendarEventStartingSoonConfig(
                        calendar_ids=["all"], minutes_before_start=minutes
                    ).model_dump(),
                )
            ],
        ),
    )


MEETING_PREP_KEY = "calendar:meeting_prep"
MEETING_REMINDER_KEY = "calendar:meeting_reminder"


CALENDAR_SYSTEM_TASKS: tuple[SystemTask, ...] = (
    _before_a_meeting(
        MEETING_PREP_KEY,
        "Meeting Briefing",
        "Researches attendees and prepares a briefing 60 minutes before each meeting.",
        (
            "Prepare a meeting briefing for the upcoming calendar event from the trigger. "
            "Get the event details (title, attendees, description, location/link). "
            "Skip solo personal events (gym, lunch, focus time). "
            "For external attendees, search the web for LinkedIn, company info, and recent news. "
            "Search user memory for past interactions with attendees. "
            "Search Gmail for recent threads related to the meeting topic. "
            "Compile a structured brief: who the user is meeting, suggested talking points, "
            "open action items, relevant background, and the join link if available."
        ),
        minutes=60,
    ),
    _before_a_meeting(
        MEETING_REMINDER_KEY,
        "Meeting Reminder",
        "A heads-up 10 minutes before any event with the join link.",
        (
            "Send the user a short reminder for the upcoming calendar event from the trigger. "
            "Include the event title, time, and join link or location if available. "
            "Keep it to 2-3 lines. This is just a heads-up, not a full briefing."
        ),
        minutes=10,
    ),
)


#: The event a calendar_event_starting_soon fire is about, as the trigger payload names it.
_TRIGGERING_EVENT = {
    "event_id": "$trigger.trigger_data.event_id",
    "calendar_id": "$trigger.trigger_data.calendar_id",
}


def _get_triggering_event() -> ToolStep:
    return ToolStep(
        id="event",
        tool=EXECUTE_TOOL_NAME,
        args={
            "task_description": "Looking up the event",
            "tool_name": "GOOGLECALENDAR_CUSTOM_GET_EVENT",
            "data": {"events": [dict(_TRIGGERING_EVENT)]},
        },
    )


def _meeting_reminder_recipe() -> PlaybookBody:
    return PlaybookBody(
        description="Look up the event that is about to start, then write a short heads-up.",
        steps=[_get_triggering_event()],
    )


def _meeting_prep_recipe() -> PlaybookBody:
    return PlaybookBody(
        description=(
            "Look up the event, recall what memory holds about its people and topic, "
            "research its external attendees, then write the briefing."
        ),
        steps=[
            _get_triggering_event(),
            ToolStep(
                id="memory",
                tool="search_memory",
                args={
                    "query": {"$ask": "a memory search for the people in this event and its topic"}
                },
            ),
            ForEachStep(
                id="research",
                tool="web_search_tool",
                for_each=AskSlot.model_validate(
                    {
                        "$ask": (
                            "the external attendees of this event worth researching: not the "
                            "user and not people at the user's own company; none for a solo "
                            "or internal event"
                        )
                    }
                ),
                max_items=3,
                args={
                    "query_text": {
                        "$ask": "a web search for this attendee: their name, company and role"
                    }
                },
            ),
        ],
    )


CALENDAR_SYSTEM_RECIPES: dict[str, Callable[[], PlaybookBody]] = {
    MEETING_PREP_KEY: _meeting_prep_recipe,
    MEETING_REMINDER_KEY: _meeting_reminder_recipe,
}
