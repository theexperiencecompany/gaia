"""The two tasks about a meeting that is about to start, and what a briefing reads."""

from datetime import timedelta
from typing import Final

MEETING_PREP_KEY: Final[str] = "calendar:meeting_prep"
MEETING_REMINDER_KEY: Final[str] = "calendar:meeting_reminder"

MEETING_PREP_BODY: Final[str] = (
    "Prepare a meeting briefing for the upcoming calendar event from the trigger. "
    "Get the event details (title, attendees, description, location/link). "
    "Skip solo personal events (gym, lunch, focus time). "
    "For external attendees, search the web for LinkedIn, company info, and recent news. "
    "Search user memory for past interactions with attendees. "
    "Search Gmail for recent threads related to the meeting topic. "
    "Compile a structured brief: who the user is meeting, suggested talking points, "
    "open action items, relevant background, and the join link if available."
)
MEETING_REMINDER_BODY: Final[str] = (
    "Send the user a short reminder for the upcoming calendar event from the trigger. "
    "Include the event title, time, and join link or location if available. "
    "Keep it to 2-3 lines. This is just a heads-up, not a full briefing."
)

#: People outside the user's own company looked up on the web, and pages read about each.
MEETING_RESEARCHED: Final[int] = 3
MEETING_PAGES_EACH: Final[int] = 3
#: Mail with the attendees: how far back, how many messages, and how much of each.
MEETING_MAIL_BACK: Final[timedelta] = timedelta(days=90)
MEETING_MAIL_READ: Final[int] = 6
MEETING_MAIL_MAX_CHARS: Final[int] = 700
#: Mail for an event with nobody on the invite, by its place and title: how much each search brings,
#: and how many of the title's longest words, which say the most, are searched for on their own.
MEETING_EVENT_MAIL_EACH: Final[int] = 4
MEETING_TITLE_WORDS: Final[int] = 3
MEETING_MEMORIES: Final[int] = 8
MEETING_TASKS_READ: Final[int] = 200
MEETING_DESCRIPTION_MAX_CHARS: Final[int] = 1_500
#: A briefing is read on the way in.
MEETING_BRIEF_MAX_WORDS: Final[int] = 180

#: What writing one is booked under.
MEETING_BRIEF_LABEL: Final[str] = "meeting_brief"
