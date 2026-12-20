"""Deterministic hints over fetched mail: areas a quick scan thinks a message touches.

A hint is only a nudge for the Inbox desk's LLM to look closely at a message (and
not skip it as automated noise). It never decides anything, extracts no truth and
performs no action. Each integration adds its own small pack of word shapes; the
scanner returns flat "area:tag" strings in a stable order.
"""

from collections.abc import Sequence
import re

_HINT_PACKS: tuple[tuple[str, tuple[tuple[str, tuple[str, ...]], ...]], ...] = (
    (
        "calendar",
        (
            (
                "flight",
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
                "lodging",
                (
                    "hotel",
                    "your stay",
                    "check-in",
                    "check in",
                    "check-out",
                    "checkout",
                    "guesthouse",
                    "airbnb",
                ),
            ),
            (
                "restaurant",
                (
                    "table for",
                    "restaurant reservation",
                    "dinner reservation",
                    "lunch reservation",
                    "dinner booking",
                ),
            ),
            (
                "appointment",
                (
                    "appointment",
                    "booking confirmed",
                    "your booking",
                    "consultation",
                    "scheduled with",
                ),
            ),
            (
                "ticket",
                ("ticket", "admission", "concert", "theatre", "theater", "event pass", "showtime"),
            ),
            (
                "meeting",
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
                    "1:1",
                    "one-on-one",
                    "can we meet",
                    "let's meet",
                    "are you free",
                ),
            ),
            (
                "booking",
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
                    "reservation",
                ),
            ),
            (
                "change",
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
            ("cancel", ("cancelled", "canceled", "cancellation", "booking cancelled")),
            (
                "deadline",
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
        ),
    ),
    (
        "crm",
        (
            (
                "lead",
                (
                    "new lead",
                    "lead",
                    "prospect",
                    "demo request",
                    "requested a demo",
                    "inbound inquiry",
                    "contact form",
                    "website form",
                    "sales inquiry",
                ),
            ),
            (
                "deal",
                (
                    "deal",
                    "opportunity",
                    "pipeline",
                    "proposal",
                    "quote",
                    "rfp",
                    "contract",
                    "renewal",
                    "negotiation",
                    "close date",
                ),
            ),
            (
                "contact",
                (
                    "new contact",
                    "contact details",
                    "introduced me to",
                    "please reach out to",
                    "warm introduction",
                ),
            ),
        ),
    ),
    (
        "tasks",
        (
            (
                "deadline",
                (
                    "deadline",
                    "due by",
                    "submit by",
                    "must be submitted",
                    "action required",
                    "respond by",
                    "please confirm",
                    "approval needed",
                    "sign and return",
                    "sign this",
                ),
            ),
        ),
    ),
    (
        "money",
        (
            (
                "payment",
                (
                    "payment due",
                    "pay your bill",
                    "bill due",
                    "invoice",
                    "amount due",
                    "overdue",
                    "failed payment",
                    "declined card",
                    "insufficient funds",
                    "billing",
                ),
            ),
            (
                "renewal",
                ("renewal", "renew", "expires", "expiring", "subscription renews", "auto-renew"),
            ),
        ),
    ),
    (
        "shipping",
        (
            (
                "package",
                (
                    "tracking number",
                    "out for delivery",
                    "shipment",
                    "package",
                    "parcel",
                    "delivered",
                    "order shipped",
                    "delivery update",
                ),
            ),
        ),
    ),
    (
        "security",
        (
            (
                "account",
                (
                    "suspicious sign-in",
                    "new sign-in",
                    "new device",
                    "password changed",
                    "account locked",
                    "account suspended",
                    "verification code",
                    "unauthorized",
                    "two-factor",
                    "recovery",
                ),
            ),
        ),
    ),
)

_HINT_PATTERNS: tuple[tuple[str, str, tuple[tuple[str, re.Pattern[str]], ...]], ...] = tuple(
    (
        area,
        tag,
        tuple(
            (phrase, re.compile(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])"))
            for phrase in phrases
        ),
    )
    for area, tags in _HINT_PACKS
    for tag, phrases in tags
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
_ICS_NAME_RE = re.compile(r"\.ics$", re.IGNORECASE)


def mail_hints(
    *,
    subject: str,
    snippet: str = "",
    body: str | None = None,
    attachment_names: Sequence[str] = (),
    attachment_types: Sequence[str] = (),
) -> tuple[str, ...]:
    """Return area:tag hints for one mail in a stable order; empty when nothing matched."""
    text = " ".join(part for part in (subject, snippet, body or "") if part).lower()
    found: list[str] = []
    for area, tag, patterns in _HINT_PATTERNS:
        if any(pattern.search(text) for _, pattern in patterns):
            found.append(f"{area}:{tag}")
    if any(_ICS_NAME_RE.search(name) for name in attachment_names) or any(
        "calendar" in mime_type.lower() for mime_type in attachment_types
    ):
        found.append("calendar:invite_file")
    if _DATE_RE.search(text) or _TIME_RE.search(text):
        found.append("calendar:has_date")
    return tuple(dict.fromkeys(found))
