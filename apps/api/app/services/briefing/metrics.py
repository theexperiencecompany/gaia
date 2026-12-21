"""Count every briefing run by its kind and how it ended, the signal the briefing alerts read.

A run that raised is FAILED; every other run ends in a BriefingRunOutcome. Every series is
created at zero when the worker serves metrics, so the first failure after a restart is an
increase increase() can see.
"""

from collections.abc import Awaitable
from typing import Final

from prometheus_client import Counter

from app.constants.briefing import BriefingKind, BriefingRunOutcome
from app.utils.prometheus_registry import register_once
from shared.py.wide_events import log

#: The outcome label of a run that raised before it could end.
FAILED: Final = "failed"

BRIEF_RUN_TOTAL = register_once(
    "gaia_brief_run_total",
    lambda: Counter(
        name="gaia_brief_run_total",
        documentation="Briefing runs by kind and how each ended; failed is a run that raised",
        labelnames=("kind", "outcome"),
    ),
)


BRIEF_UNWRITTEN_TOTAL = register_once(
    "gaia_brief_unwritten_total",
    lambda: Counter(
        name="gaia_brief_unwritten_total",
        documentation="Briefs that failed for good: a model call (composition or voice) failed its check on every attempt of every try",
        labelnames=("call",),
    ),
)
#: The brief's checked model calls, each one a label of gaia_brief_unwritten_total.
BRIEF_CHECKED_CALLS = ("composition", "voice")


async def counted_run(kind: BriefingKind, run: Awaitable[BriefingRunOutcome]) -> BriefingRunOutcome:
    """Await one briefing run, counting how it ended and recording it on the wide event."""
    try:
        outcome = await run
    except Exception:
        BRIEF_RUN_TOTAL.labels(kind, FAILED).inc()
        log.set_ns("briefing", outcome=FAILED)
        raise
    BRIEF_RUN_TOTAL.labels(kind, outcome.value).inc()
    log.set_ns("briefing", outcome=outcome.value)
    return outcome


def count_unwritten(call: str) -> None:
    """Count a brief one of whose model calls never passed its check, so the team is alerted."""
    BRIEF_UNWRITTEN_TOTAL.labels(call).inc()


def create_brief_run_series() -> None:
    """Create every briefing run series at zero, so its first increment is visible."""
    for kind in BriefingKind:
        for outcome in [*(o.value for o in BriefingRunOutcome), FAILED]:
            BRIEF_RUN_TOTAL.labels(kind, outcome)
    for call in BRIEF_CHECKED_CALLS:
        BRIEF_UNWRITTEN_TOTAL.labels(call)
