"""The nightly product totals: what is counted, and how far back a missed night is made up."""

from enum import StrEnum
from typing import Literal

#: Finished days a run looks back over for one that was never counted.
TOTALS_CATCH_UP_DAYS = 7
#: The surface of a count that belongs to no one app (a signup, a workflow run).
EVERY_SURFACE: Literal["all"] = "all"
#: When the night's run starts, UTC: every timezone's use of the day before has landed.
TOTALS_HOUR = 1
TOTALS_MINUTE = 5


class ProductMetric(StrEnum):
    """One thing counted per UTC day."""

    SIGNUPS = "signups"
    ACTIVE_USERS = "active_users"
    MESSAGES = "messages"
    #: Runs of the tasks GAIA does; the name is from when those were workflows.
    WORKFLOW_RUNS = "workflow_runs"
    BRIEFS = "briefs"
