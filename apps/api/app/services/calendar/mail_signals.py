"""Deterministic calendar hints over fetched mail: what looks like it touches the user's calendar.

Never a verdict and never an action. The Inbox desk's LLM reads the mail and decides;
this scanner only says which messages are worth a closer look (so an automated booking
confirmation is not skipped as noise) and which calendar-shaped words and date forms it saw.
"""

from collections.abc import Sequence
import re

from app.constants.calendar import CalendarHint

_HINT_WORDS: tuple[tuple[CalendarHint, tuple[str, ...]], ...] = (
    (
        CalendarHint.FLIGHT,
        (
            "flight",
            "boarding pass",
            "departure gate",
            "gate change",
            "pnr",
            "e-ticket",
            "airline",
            "itinerary",
        ),
    ),
    (
        CalendarHint.LODGING,
        (
            "hotel",
            "your stay",
            "check-in",
            "check in",
            "check-out",
            "checkout",
            "guesthouse",
            "airbnb",
            "reservation",
        ),
    ),
    (
        CalendarHint.RESTAURANT,
        (
            "table for",
            "restaurant reservation",
            "dinner reservation",
            "lunch reservation",
            "dinner booking",
        ),
    ),
    (
        CalendarHint.APPOINTMENT,
        (
            "appointment",
            "booking confirmed",
            "your booking",
            "consultation",
            "scheduled with",
            "reminder for your",
        ),
    ),
    (
        CalendarHint.TICKET,
        ("ticket", "admission", "concert", "theatre", "theater", "event pass", "showtime"),
    ),
    (
        CalendarHint.MEETING,
        (
            "meeting",
            "calendar invite",
            "invite",
            "rsvp",
            "schedule a call",
            "phone call",
            "video call",
            "zoom",
            "google meet",
            "teams meeting",
            "catch up",
            "sync",
            "1:1",
            "one-on-one",
            "can we meet",
            "let's meet",
            "are you free",
        ),
    ),
    (
        CalendarHint.BOOKING,
        (
            "confirmation number",
            "confirmation code",
            "booking reference",
            "booking number",
            "reservation number",
            "reservation code",
            "order confirmation",
            "confirmation",
            "booked",
        ),
    ),
    (
        CalendarHint.CHANGE,
        (
            "rescheduled",
            "reschedule",
            "time changed",
            "date changed",
            "booking updated",
            "new time",
            "moved to",
            "flight changed",
            "schedule change",
        ),
    ),
    (
        CalendarHint.CANCEL,
        ("cancelled", "canceled", "cancellation", "booking cancelled", "reservation cancelled"),
    ),
    (
        CalendarHint.DEADLINE,
        (
            "deadline",
            "due by",
            "due date",
            "submit by",
            "expires",
            "expiry",
            "renewal",
            "payment due",
        ),
    ),
)

_HINT_PATTERNS: tuple[tuple[CalendarHint, tuple[re.Pattern[str], ...]], ...] = tuple(
    (
        hint,
        tuple(re.compile(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])") for word in words),
    )
    for hint, words in _HINT_WORDS
)

_DATE_RE = re.compile(
    r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)"
    r"|(?<!\d)\d{1,2}/\d{1,2}(?:/\d{2,4})?(?!\d)"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\b"
    r"|\b\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b"
    r"|\b(?:mon|tues?|wed|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b",
    re.IGNORECASE,
)
_TIME_RE = re.compile(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b", re.IGNORECASE)


def calendar_hints(
    *,
    subject: str,
    snippet: str = "",
    body: str | None = None,
    attachment_names: Sequence[str] = (),
) -> tuple[CalendarHint, ...]:
    """Return the calendar-shaped clues in one mail, in a stable order; empty when there are none."""
    text = " ".join(part for part in (subject, snippet, body or "") if part).lower()
    found = [
        hint
        for hint, patterns in _HINT_PATTERNS
        if any(pattern.search(text) for pattern in patterns)
    ]
    if any(name.lower().endswith(".ics") for name in attachment_names):
        found.append(CalendarHint.INVITE_FILE)
    if _DATE_RE.search(text) or _TIME_RE.search(text):
        found.append(CalendarHint.HAS_DATE)
    return tuple(found)
