"""Count every background memory job by how it ended: the memory alert's signal.

These jobs run after the reply, so a failure is invisible to the user and to every request
metric. Each series is created at zero when the API starts serving metrics.
"""

from collections.abc import Generator
import contextlib
from enum import StrEnum

from prometheus_client import Counter

from app.utils.prometheus_registry import register_once


class MemoryJob(StrEnum):
    """A background job that writes memory."""

    RETAIN = "retain"
    CONSOLIDATE = "consolidate"


class MemoryJobOutcome(StrEnum):
    """How one memory job ended."""

    OK = "ok"
    FAILED = "failed"


MEMORY_JOB_TOTAL = register_once(
    "gaia_memory_job_total",
    lambda: Counter(
        name="gaia_memory_job_total",
        documentation="Background memory writes by job and outcome",
        labelnames=("job_name", "outcome"),
    ),
)


@contextlib.contextmanager
def count_memory_job(job: MemoryJob) -> Generator[None]:
    """Count the wrapped job as ok, or as failed when it raises."""
    try:
        yield
    except Exception:
        MEMORY_JOB_TOTAL.labels(job.value, MemoryJobOutcome.FAILED.value).inc()
        raise
    else:
        MEMORY_JOB_TOTAL.labels(job.value, MemoryJobOutcome.OK.value).inc()


def create_memory_job_series() -> None:
    """Create every memory job series at zero, so its first increment is visible."""
    for job in MemoryJob:
        for outcome in MemoryJobOutcome:
            MEMORY_JOB_TOTAL.labels(job.value, outcome.value)
