"""Prometheus counters for playbooks written and replayed, the signal the playbook alerts read.

Every label is a closed set. Every series an alert reads is created at zero when the worker starts
serving metrics, so the first failure after a restart is an increase from 0 rather than a new
series increase() cannot see.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from prometheus_client import Counter

from app.models.playbook_models import PlaybookRefusal, PlaybookRunStatus
from app.utils.prometheus_registry import register_once


class PlaybookLearning(StrEnum):
    """What came of one answer, or one try, at writing a playbook."""

    WRITTEN = "written"
    #: The runs went about it differently each time, so there is nothing to repeat.
    NOT_WORTH_IT = "not_worth_it"
    #: One answer did not hold and was sent back.
    REFUSED = "refused"
    #: No answer held; the task stays with the agent until it has more runs.
    GAVE_UP = "gave_up"


#: The reason label on an outcome that needs none.
NO_REASON: Final = "none"

PLAYBOOK_LEARN_TOTAL = register_once(
    "gaia_playbook_learn_total",
    lambda: Counter(
        name="gaia_playbook_learn_total",
        documentation="Playbooks written from a task's runs, by what came of it",
        labelnames=("outcome", "reason"),
    ),
)

PLAYBOOK_REPLAY_TOTAL = register_once(
    "gaia_playbook_replay_total",
    lambda: Counter(
        name="gaia_playbook_replay_total",
        documentation="Playbook replays by the outcome the record check gave them",
        labelnames=("status",),
    ),
)

#: The statuses a finished replay can end in; NOT_RUN is the absence of one.
REPLAY_STATUSES: Final = (
    PlaybookRunStatus.SUCCESS,
    PlaybookRunStatus.SUSPECT,
    PlaybookRunStatus.FAILED,
)


def record_learning(outcome: PlaybookLearning, refusal: PlaybookRefusal | None = None) -> None:
    """Count what came of writing a playbook; a refusal is labelled by its first problem's kind."""
    reason = refusal.value if refusal is not None else NO_REASON
    PLAYBOOK_LEARN_TOTAL.labels(outcome.value, reason).inc()


def record_replay(status: PlaybookRunStatus) -> None:
    """Count one finished replay by the status its record check gave it."""
    PLAYBOOK_REPLAY_TOTAL.labels(status.value).inc()


def create_alerted_series() -> None:
    """Create every series a playbook alert reads, at zero, so its first increment is visible."""
    PLAYBOOK_LEARN_TOTAL.labels(PlaybookLearning.GAVE_UP.value, NO_REASON)
    for status in REPLAY_STATUSES:
        PLAYBOOK_REPLAY_TOTAL.labels(status.value)
