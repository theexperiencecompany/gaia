"""Count every message GAIA wrote from facts by how it ended, the signal the tell-failures alert reads.

sent is a message written and handed to the notify pipeline; failed is one whose write
never succeeded, so the user got nothing. Both series are created at zero at startup,
so the first failure after a restart is an increase increase() can see.
"""

from enum import StrEnum

from prometheus_client import Counter

from app.utils.prometheus_registry import register_once


class TellOutcome(StrEnum):
    """How one tell ended."""

    SENT = "sent"
    #: Written and waiting for the user's quiet hours to end before a chat gets it.
    HELD = "held"
    #: Not written, or written and refused by every channel it was routed to.
    FAILED = "failed"


_TELL_TOTAL = register_once(
    "gaia_tell_total",
    lambda: Counter(
        name="gaia_tell_total",
        documentation="Messages GAIA wrote from facts, by outcome; failed is one the user never got",
        labelnames=("outcome",),
    ),
)


def count_tell(outcome: TellOutcome) -> None:
    """Count one tell by how it ended."""
    _TELL_TOTAL.labels(outcome.value).inc()


def create_tell_series() -> None:
    """Create every tell series at zero, so its first increment is visible."""
    for outcome in TellOutcome:
        _TELL_TOTAL.labels(outcome.value)
