"""Count reminders and task runs by how they ended, and how late they started: the scheduler alerts' signal.

failed is a ring or a run that raised or reported failure; reaped is a run whose worker went quiet.
Lateness is the time between when it was due and when it was taken.
Every series is created at zero when the API and the worker start serving metrics.
"""

from datetime import datetime
from enum import StrEnum
from typing import Final

from prometheus_client import Counter, Histogram

from app.utils.prometheus_registry import register_once


class ScheduledTaskKind(StrEnum):
    """What came due."""

    REMINDER = "reminder"
    TASK = "task"
    MONITOR = "monitor"


class ScheduledTaskOutcome(StrEnum):
    """How it ended."""

    OK = "ok"
    FAILED = "failed"
    REAPED = "reaped"
    # The user stopped the run it started.
    STOPPED = "stopped"


#: Edges at the 1 and 5 minute lateness a reminder is felt at.
_LATENESS_BUCKETS: Final[tuple[float, ...]] = (1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600)

SCHEDULED_TASK_TOTAL = register_once(
    "gaia_scheduled_task_total",
    lambda: Counter(
        name="gaia_scheduled_task_total",
        documentation="Reminders and task runs by outcome; reaped is a run whose worker went quiet",
        labelnames=("kind", "outcome"),
    ),
)

SCHEDULED_TASK_LATENESS_SECONDS = register_once(
    "gaia_scheduled_task_lateness_seconds",
    lambda: Histogram(
        name="gaia_scheduled_task_lateness_seconds",
        documentation="When it was due to when it was taken, in seconds",
        labelnames=("kind",),
        buckets=_LATENESS_BUCKETS,
    ),
)


def observe_outcome(kind: ScheduledTaskKind, outcome: ScheduledTaskOutcome) -> None:
    """Count one reminder or run by how it ended."""
    SCHEDULED_TASK_TOTAL.labels(kind.value, outcome.value).inc()


def observe_lateness(kind: ScheduledTaskKind, due_at: datetime, now: datetime) -> None:
    """Record how long past its time it was taken."""
    late = (now - due_at).total_seconds()
    SCHEDULED_TASK_LATENESS_SECONDS.labels(kind.value).observe(max(0.0, late))


def create_scheduled_task_series() -> None:
    """Create every scheduler series at zero, so its first increment is visible."""
    for kind in ScheduledTaskKind:
        SCHEDULED_TASK_LATENESS_SECONDS.labels(kind.value)
        for outcome in ScheduledTaskOutcome:
            SCHEDULED_TASK_TOTAL.labels(kind.value, outcome.value)
