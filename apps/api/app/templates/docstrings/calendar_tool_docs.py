"""Docstrings for calendar-related tools."""

CUSTOM_CREATE_EVENT = """
CALENDAR: CREATE EVENT(S)

Creates one or more calendar events. Supports batch creation with ID mapping for adding recurrence.

TIMEZONE: Use ISO format with user's timezone: "2025-01-15T10:00:00"

Args:
    events (List): List of events to create, each with:
        - summary (str): Required. Title.
        - start_datetime (str): Required. Start time (ISO format).
        - end_datetime (str): Optional. End time (ISO format, same style as start). Omit for a 30min event. For all-day events this is the last day (inclusive).
        - calendar_id (str): Calendar ID, default "primary".
        - description, location, attendees: Optional.
        - is_all_day (bool): Default False.

Returns:
    {
        "created": true,
        "created_events": [{"index": 0, "summary": "...", "event_id": "abc123", ...}],
        "errors": [{"index": 1, "summary": "...", "error": "..."}]
    }
    Creation is immediate; under approval gating the approval card confirms.
    Use event_id with ADD_RECURRENCE to make events recurring.
    A non-empty "errors" means only some events were created: tell the user which failed.
"""

CUSTOM_GET_DAY_SUMMARY = """
CALENDAR: GET DAY SUMMARY

Gets a quick summary of a day's schedule including events, busy hours, and next upcoming event.
Uses user's timezone from their profile preferences.

USE THIS TOOL FIRST when user asks:
• "What does my day look like?"
• "What's on my schedule today/tomorrow?"
• "Am I busy on Thursday?"

Args:
    date (str): Optional. Date to get summary for (YYYY-MM-DD). Defaults to today.

Returns:
    {
        "date": "2025-01-15",
        "events": [...],
        "next_event": {...} or null,
        "busy_hours": 5.5,
        "calendars_not_read": [...]
    }
    Each event is as GOOGLECALENDAR_CUSTOM_FETCH_EVENTS returns it. busy_hours leaves out what they
    declined and what leaves their time free. calendars_not_read is there only when a calendar did
    not answer: say so, never call the day free.
"""

CUSTOM_LIST_CALENDARS = """
CALENDAR: LIST CALENDARS

Lists all calendars accessible to the user.

Args:
    short (bool): If True (default), return only essential fields (id, summary, description, backgroundColor).

Returns:
    Dict with success status and list of calendars.
"""

CUSTOM_FETCH_EVENTS = """
CALENDAR: FETCH EVENTS

Fetches events from one or more calendars within an optional time range.

USAGE:
• "What does my day look like?", "my dentist appointment" → calendar_ids=None (reads ALL of them)
• They named one calendar ("my work calendar") → calendar_ids=["calendar_id_here"]

DEFAULT BEHAVIOR: If calendar_ids is None, fetches from ALL user's selected calendars.

Args:
    calendar_ids (List[str]): Optional. Calendar IDs to fetch from. If None, fetches from all selected calendars.
    time_min (str): Optional. Start time filter in ISO format. Defaults to current time.
    time_max (str): Optional. End time filter in ISO format.
    max_results (int): Maximum events to return per calendar (1-250), default 30.

Returns:
    {"events": [...], "has_more": false, "calendars_not_read": [...]}
    Each event has its id and calendar_id (what PATCH_EVENT, DELETE_EVENT and GET_EVENT take), title,
    times and calendar, and where there is something to say: location, your_answer (accepted,
    tentative, needs_action, declined), organizer, guests with their answers, video_link, notes (cut
    short; GET_EVENT has the rest), repeats, leaves_time_free.
    An event they declined is not one they will be at. calendars_not_read is there only when a
    calendar did not answer: say so, never call the time free.
"""

CUSTOM_FIND_EVENT = """
CALENDAR: SEARCH/FIND EVENT

Searches events by text query: titles, descriptions, places and guests. It looks on their selected
calendars, and on the others when none of those has a match.

Args:
    query (str): Required. Search query text.
    time_min (str): Optional. Start time filter in ISO format.
    time_max (str): Optional. End time filter in ISO format.

Returns:
    {"events": [...]}, each as GOOGLECALENDAR_CUSTOM_FETCH_EVENTS returns it.
"""

CUSTOM_FIND_FREE_TIME = """
CALENDAR: FIND FREE TIME

Finds when the user is free, over all their selected calendars at once. Declined events and events
that leave their time free do not count.

USE THIS TOOL for "am I free at 4?", "when can I fit an hour?", "first free slot after 5".

Args:
    time_min (str): Required. Start of the time to look in (ISO format, their local time).
    time_max (str): Required. End of the time to look in.
    minutes (int): The shortest free stretch to return, default 30.

Returns:
    {"free": [{"start": "...", "end": "..."}], "taken_by": [...], "calendars_not_read": [...]}
    free is in order and in their time zone; taken_by is what takes the rest, each as
    GOOGLECALENDAR_CUSTOM_FETCH_EVENTS returns it. calendars_not_read is there only when a calendar
    was not read to the end: say so, never call the time free.
"""

CUSTOM_GET_EVENT = """
CALENDAR: GET EVENT(S)

Gets one or more calendar events by ID.

Args:
    events (List): List of events to get, each with:
        - event_id (str): Required. The event ID.
        - calendar_id (str): Calendar ID, default "primary".

Returns:
    {
        "events": [{"event_id": "...", "calendar_id": "...", "event": {...}}],
        "not_found": [{"event_id": "...", "calendar_id": "..."}],
        "errors": [{"event_id": "...", "calendar_id": "...", "error": "..."}]
    }
    "not_found" lists events Google could not find for this account (deleted, a stale ID, or a
    calendar the account cannot see): say so; retry only with a corrected ID or calendar.
    A non-empty "errors" lists the events that could not be retrieved: tell the user which failed.
"""

CUSTOM_DELETE_EVENT = """
CALENDAR: DELETE EVENT(S)

Deletes one or more calendar events.

Args:
    events (List): List of events to delete, each with:
        - event_id (str): Required. The event ID.
        - calendar_id (str): Calendar ID, default "primary".
    send_updates (str): Notify attendees: 'all', 'externalOnly', 'none'. Default 'all'.

Returns:
    {
        "deleted": [{"event_id": "...", "calendar_id": "..."}],
        "not_found": [{"event_id": "...", "calendar_id": "..."}],
        "errors": [{"event_id": "...", "calendar_id": "...", "error": "..."}]
    }
    "not_found" lists events Google could not find for this account (already deleted, a stale ID,
    or a calendar the account cannot see): retry only with a corrected ID or calendar.
    A non-empty "errors" lists the events that could not be deleted: tell the user which failed.
"""

CUSTOM_PATCH_EVENT = """
CALENDAR: UPDATE/PATCH EVENT

Updates an existing calendar event. Only the fields provided will be updated.

Args:
    event_id (str): Required. The event ID to update.
    calendar_id (str): Calendar ID, default "primary".
    summary (str): Optional. New title.
    description (str): Optional. New description.
    start_datetime (str): Optional. New start time (ISO format). Alone, it moves the event and keeps its length;
        an all-day event given a time becomes 30 minutes, so give its end too.
    end_datetime (str): Optional. New end time (ISO format).
    location (str): Optional. New location.
    attendees (List[str]): Optional. Every guest after the change, those already invited included.
    send_updates (str): Notify attendees: 'all', 'externalOnly', 'none'. Default 'all'.

Returns:
    Dict with success status and updated event details.
"""

CUSTOM_ADD_RECURRENCE = """
CALENDAR: ADD RECURRENCE

Adds a recurrence pattern to an existing event. Use this to make an event repeating.

RECURRENCE PATTERNS (RFC 5545):

FREQUENCY VALUES:
- "DAILY": Repeats every N days
- "WEEKLY": Repeats every N weeks (use by_day for specific days)
- "MONTHLY": Repeats every N months
- "YEARLY": Repeats every N years

EXAMPLES:

1. Every Monday and Wednesday:
   frequency="WEEKLY", by_day=["MO", "WE"]

2. Every 2 weeks on Friday:
   frequency="WEEKLY", interval=2, by_day=["FR"]

3. Daily for 10 occurrences:
   frequency="DAILY", count=10

4. Weekly until Dec 31, 2025:
   frequency="WEEKLY", until_date="2025-12-31", by_day=["MO"]

5. Monthly on the first Monday:
   frequency="MONTHLY", by_day=["1MO"]

RULES:
- Use either 'count' OR 'until_date', not both
- by_day values: 'SU', 'MO', 'TU', 'WE', 'TH', 'FR', 'SA'
- Can prefix with number for nth occurrence (e.g., '1MO' = first Monday)

Args:
    event_id (str): Required. Event ID to add recurrence to.
    calendar_id (str): Calendar ID, default "primary".
    frequency (str): Required. One of: "DAILY", "WEEKLY", "MONTHLY", "YEARLY".
    interval (int): Interval between occurrences, default 1.
    count (int): Optional. Number of occurrences (don't use with until_date).
    until_date (str): Optional. End date "YYYY-MM-DD" (don't use with count).
    by_day (List[str]): Optional. Days of week: 'SU', 'MO', 'TU', 'WE', 'TH', 'FR', 'SA'.

Returns:
    Dict with success status, updated event, and RRULE string.
"""
