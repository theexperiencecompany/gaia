"""Docstring templates for reminder tools (see CREATE_REMINDER for limits/payload details)."""

CREATE_REMINDER = """
Create a reminder: a notification to the user at a time, once or on a schedule.

When it fires, pick the one that matches what they said:
- "in 5 minutes", "in 2 hours": delay_seconds. The server works out the time; never do it yourself.
- "at 3 PM", "tomorrow at 9 AM": scheduled_at, as the clock time they said. It is read in their
  home timezone; pass timezone_offset only when they name a timezone ("9 AM EST").
- "every weekday at 9": repeat, a 5-field cron in their home timezone ("0 9 * * 1-5"), at most
  once an hour. A faster one is refused: offer hourly or a one-off. Add scheduled_at only to move
  the first run.

max_occurrences ("for 5 days") and stop_after (a date) end a repeating one, only when they ask.

Write title and body the way you would text them ("Drink water", "time to drink some water, stay
hydrated!"): second person, no IDs, no internal jargon, no markdown.
"""


LIST_USER_REMINDERS = """
List all scheduled reminders for a user.

Use this to retrieve all upcoming or past reminders for a user. Returns reminders, optionally filtered by status.

Args:
    status (str, optional): Filter by state (e.g., "scheduled", "completed").

Returns:
    list[dict]: List of reminder objects.
"""


GET_REMINDER = """
Get full details of a specific reminder by ID.

Use this to inspect a reminder's type, schedule, payload, and current state. Especially useful before editing or cancelling.

Args:
    reminder_id (str): The ID of the reminder to fetch.

Returns:
    dict: Full reminder object or error.
"""


DELETE_REMINDER = """
Cancel a scheduled reminder.

Use this when a user no longer wants a reminder to run. It marks the reminder as cancelled and prevents future execution.

Args:
    reminder_id (str): The ID of the reminder to cancel.

Returns:
    dict: Confirmation of cancellation or error.
"""


UPDATE_REMINDER = """
Update an existing reminder's configuration.

Use this to modify reminder schedule, recurrence, or payload. Useful for rescheduling or changing reminder content.

Args:
    reminder_id (str): The ID of the reminder to update.
    scheduled_at (str, optional): New time it fires next (YYYY-MM-DD HH:MM:SS, the user's local time).
    timezone_offset (str, optional): Timezone offset for scheduled_at in (+|-)HH:MM format.
    repeat (str, optional): New 5-field cron for recurrence; fires at most once an hour. Sets the next fire too, so to change the time of every run send it alone.
    max_occurrences (int, optional): New limit on runs.
    stop_after (str, optional): New expiration date/time (YYYY-MM-DD HH:MM:SS format).
    stop_after_timezone_offset (str, optional): Timezone offset for stop_after in (+|-)HH:MM format.
    payload (dict, optional): New title and body for the reminder.

Returns:
    dict: Update status or error.
"""


SEARCH_REMINDERS = """
Search through user's reminders using text query.

Use this to semantically search reminders using keywords found in their title or content. Works with reminder titles and bodies.

Args:
    query (str): Natural language query or keyword (e.g., "doctor", "follow up").

Returns:
    list[dict]: Matching reminders or error.
"""
