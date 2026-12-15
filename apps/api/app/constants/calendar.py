"""Calendar-related constants."""

from datetime import timedelta
from enum import StrEnum
from typing import Final

# Fallback color for an unmapped calendar_id; single source so calendar_tool.py,
# calendar_service.py, and the frontend's CalendarListCard.tsx agree on the default.
DEFAULT_CALENDAR_COLOR = "#00bbff"

# Google's alias for the primary calendar; calendarList reports that calendar under its real id.
PRIMARY_CALENDAR_ALIAS = "primary"

# Length a created event gets when the caller gives a start but no end_datetime.
DEFAULT_EVENT_DURATION = timedelta(minutes=30)

# The WebSocket push a user's clients get after GAIA changed one of their calendar events.
CALENDAR_CHANGED_EVENT: Final = "calendar.changed"


class CalendarHint(StrEnum):
    """A deterministic clue that a fetched mail mentions something calendar-shaped.

    A nudge for the Inbox desk's LLM to look, never a verdict: the LLM decides what
    the mail actually means and whether anything belongs on the user's calendar.
    """

    FLIGHT = "flight"
    LODGING = "lodging"
    RESTAURANT = "restaurant"
    APPOINTMENT = "appointment"
    TICKET = "ticket"
    MEETING = "meeting"
    BOOKING = "booking"
    CHANGE = "change"
    CANCEL = "cancel"
    DEADLINE = "deadline"
    INVITE_FILE = "invite_file"
    HAS_DATE = "has_date"


class BookingIntent(StrEnum):
    """What a mail's calendar line asks GAIA to do."""

    CREATE = "create"
    CHANGE = "change"
    CANCEL = "cancel"


class BookingKind(StrEnum):
    """What a calendar item read out of mail is, for the proposal canvas and analytics."""

    FLIGHT = "flight"
    HOTEL = "hotel"
    RENTAL_CAR = "rental_car"
    TRAIN = "train"
    RESTAURANT = "restaurant"
    TICKET = "ticket"
    APPOINTMENT = "appointment"
    DEADLINE = "deadline"
    MEETING = "meeting"
    ICS_EVENT = "ics_event"
    OTHER = "booking"
