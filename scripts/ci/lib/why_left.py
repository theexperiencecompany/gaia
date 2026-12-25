"""Yesterday's "What stopped you?" answers behind analytics.py why-left: totals only, no people."""

from __future__ import annotations

from collections.abc import Sequence

EVENT = "nurture:reason_given"

#: Yesterday as the founder lives it (IST), so a late scheduled run still reports a whole day.
QUERY = """
SELECT properties.reason, count(DISTINCT distinct_id)
FROM events
WHERE event = {event}
  AND toDate(toTimeZone(timestamp, 'Asia/Kolkata'))
      = toDate(toTimeZone(now(), 'Asia/Kolkata')) - 1
GROUP BY properties.reason
"""

#: The catalog's WhyLeftReason values, in the order and words the email offers them.
LABELS = {
    "too_expensive": "it costs too much",
    "unsure_what_it_does": "not sure what it does",
    "payment_failed": "the payment didn't go through",
    "not_now": "not now",
}


def digest(rows: Sequence[Sequence[object]]) -> str | None:
    """Return the message for the day's (reason, people) rows; None when nobody answered."""
    counts = {str(reason): int(str(people)) for reason, people in rows}
    if not counts:
        return None
    unknown = counts.keys() - LABELS.keys()
    if unknown:
        raise ValueError(f"unknown why-left reasons in PostHog: {', '.join(sorted(unknown))}")
    lines = [f"• {label}: {counts[reason]}" for reason, label in LABELS.items() if reason in counts]
    return "\n".join(["What stopped people who left at the price, yesterday:", *lines])
