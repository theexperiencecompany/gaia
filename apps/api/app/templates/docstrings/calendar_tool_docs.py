"""Docstrings for calendar-related tools."""

CUSTOM_FILE_CALENDAR_BOOKING = """
CALENDAR: FILE ONE BOOKING OR MEETING FROM MAIL

Files one calendar item you read out of an email: a provider confirmation, a
booking, a meeting a person asks for, or a change or cancellation of an event
the user already has. You read the mail and pass the fields exactly as it says
them; GAIA checks the dates, runs the user's auto-add policy, proposes what
needs confirming, checks the slot and does the calendar work.

Use this, not CREATE EVENT, for every mail that puts something on the user's
calendar. Never invent a date, time, place or reference the mail does not say;
a mail with no real date or time is not filed.

Fields:
    intent: create (default) | change | cancel. change and cancel need the
        confirmation_ref the mail names.
    kind: flight | hotel | rental_car | train | restaurant | ticket |
        appointment | deadline | meeting | ics_event | booking.
    summary: short title for the event, as the mail names it.
    start: ISO 8601 with offset (2026-03-02T09:30:00+05:30), or YYYY-MM-DD for
        an all-day event. Recurring daily mail without a specific date is not
        filed as one event.
    end: same form; omit to use one hour (one day for an all-day event).
    all_day: true for an all-day event.
    timezone: IANA name (Asia/Kolkata) only when start has no offset.
    location: address or join link when the mail says.
    organizer_email: who sent the invite or booking, when known.
    confirmation_ref: the booking/confirmation reference the mail names.
    provider_confirmed: true only when the provider's own mail confirms the
        user's OWN booking; false for anything a person sent.
    thread_id, message_id, source: where you read it.

Returns:
    {"outcome": "auto_added" | "proposed" | "exists" | "updated" | "deleted" | "skipped",
     "todo_id": "..." | null, "event_id": "..." | null, "reason": "..." | null}
    auto_added: added to the calendar and its event todo opened.
    proposed: a proposed-event todo the user confirms; report it as a finding.
    skipped: not filed; reason says why (past, no_start, cancel_unmatched, ...).
"""

CUSTOM_IMPORT_ICS_INVITE = """
CALENDAR: IMPORT AN INVITE FILE FROM MAIL

Reads the .ics invite attachment on one Gmail message and proposes each event in
it as a proposed-event todo the user confirms. Use this when a mail carries an
invite file (a message with calendar_hint "invite_file") instead of typing the
event fields yourself.

Args:
    message_id (str): The Gmail message id carrying the .ics attachment.

Returns:
    {"outcomes": [{"outcome": "proposed" | "exists" | "skipped",
                   "todo_id": "..." | null, "reason": "..." | null}, ...]}
"""

CUSTOM_CONFIRM_CALENDAR_PROPOSAL = """
CALENDAR: CONFIRM A PROPOSED EVENT

Confirms one proposed-event todo the user was shown (a booking or invite from
mail GAIA proposed instead of adding). It creates the calendar event, opens the
event's own todo with its prep and packet, and completes the proposal. Find the
proposal todo first (search todos for its title) and pass its id.

Args:
    todo_id (str): The proposed-event todo id.

Returns:
    {"confirmed": true, "event_id": "..."} on success, or
    {"confirmed": false, "reason": "not_found" | "not_a_proposal" |
     "already_completed" | "unpaid" | "invalid_proposal"}.
Tell the user what happened in plain words on any false.
"""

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
        "total_events": N,
        "next_event": {...} or null,
        "busy_hours": 5.5
    }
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
• "What does my day look like?" → calendar_ids=None (fetches ALL selected calendars)
• Events from specific calendar → calendar_ids=["calendar_id_here"]
• Events from primary only → calendar_ids=["primary"]

DEFAULT BEHAVIOR: If calendar_ids is None, fetches from ALL user's selected calendars.

Args:
    calendar_ids (List[str]): Optional. Calendar IDs to fetch from. If None, fetches from all selected calendars.
    time_min (str): Optional. Start time filter in ISO format. Defaults to current time.
    time_max (str): Optional. End time filter in ISO format.
    max_results (int): Maximum events to return (1-250), default 50.

Returns:
    Dict with success status, events list, calendars_fetched, and has_more flag.
"""

CUSTOM_FIND_EVENT = """
CALENDAR: SEARCH/FIND EVENT

Searches for events by text query. Searches event titles, descriptions, and other text fields.

Args:
    query (str): Required. Search query text.
    calendar_id (str): Calendar ID to search, default "primary".
    time_min (str): Optional. Start time filter in ISO format.
    time_max (str): Optional. End time filter in ISO format.

Returns:
    Dict with success status, matching events, and count.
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
    start_datetime (str): Optional. New start time (ISO format).
    end_datetime (str): Optional. New end time (ISO format).
    location (str): Optional. New location.
    attendees (List[str]): Optional. New attendees list.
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
