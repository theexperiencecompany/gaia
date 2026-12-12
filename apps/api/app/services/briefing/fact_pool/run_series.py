"""Workflow runs per day, from the executions store: the ones that succeeded and the ones that failed.

The briefing's own workflows are left out by the read; a run still going or skipped is
neither.
"""

from app.constants.briefing import GAIA_APP_NAME, GAIA_SOURCE
from app.models.brief_pool_models import DataSeries, RunsPerDay
from app.services.briefing.clock import DayWindow
from app.services.briefing.fact_pool.series import SeriesName, day_series

_SUCCEEDED = SeriesName(
    id="workflows_succeeded",
    label="Workflow runs that succeeded",
    unit="runs",
    source=GAIA_SOURCE,
    app=GAIA_APP_NAME,
)
_FAILED = SeriesName(
    id="workflows_failed",
    label="Workflow runs that failed",
    unit="runs",
    source=GAIA_SOURCE,
    app=GAIA_APP_NAME,
)


def run_series(runs: RunsPerDay, window: DayWindow) -> list[DataSeries]:
    """Return the runs that succeeded and failed on each day; a series with none is left out."""
    found = (
        day_series(_SUCCEEDED, [float(n) for n in runs.succeeded], window),
        day_series(_FAILED, [float(n) for n in runs.failed], window),
    )
    return [series for series in found if series is not None]
