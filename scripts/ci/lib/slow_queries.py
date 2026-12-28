"""Production's query statistics behind database.py slow-queries: which query got costly, and what to say.

PlanetScale measures every statement. A day is compared with the week before it, so a query that
has always been this costly is not reported again every morning. The bounds were set on the first
two weeks after the move to Postgres: they name the nightly cleanup on the day it shipped (49% of
the day's query time) and stay quiet on 8 of 12 days.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

BASELINE_DAYS = 7
#: The app's database role; the metrics scraper and people's consoles use others.
APP_ROLE = "gaia_app"
#: Run less often than this in a day, it is someone's one-off analysis.
MIN_RUNS = 20
#: A query taking this much of the day's query time, and at least twice its usual share, crowds out the rest.
HEAVY_SHARE = 0.10
HEAVY_MS = 30_000
SHARE_GROWTH = 2
#: A query this many times slower than its week before, and slow enough for a person to notice.
SLOWER_RATIO = 3
SLOWER_AVERAGE_MS = 50
SLOWER_MS = 20_000
SQL_SHOWN = 300


@dataclass(frozen=True)
class QueryStats:
    """One query pattern's day, or week."""

    fingerprint: str
    sql: str
    runs: int
    total_ms: float

    @property
    def average_ms(self) -> float:
        """Return how long one run takes."""
        return self.total_ms / self.runs


@dataclass(frozen=True)
class CostlyQuery:
    """A query that takes more of the database than it did."""

    stats: QueryStats
    share: float
    usual_share: float
    usual_average_ms: float | None


def stats_from_api(rows: Sequence[Mapping[str, object]]) -> list[QueryStats]:
    """Read the insights API's query patterns, leaving out those that only ever failed."""
    stats = [
        QueryStats(
            fingerprint=str(row["fingerprint"]),
            sql=str(row["normalized_sql"]),
            runs=int(str(row["query_count"])),
            total_ms=float(str(row["sum_total_duration_millis"])),
        )
        for row in rows
    ]
    return [each for each in stats if each.runs and each.total_ms]


def costly_queries(day: Sequence[QueryStats], week: Sequence[QueryStats]) -> list[CostlyQuery]:
    """Return the day's queries that got costly against the week before, costliest first."""
    day_ms = sum(each.total_ms for each in day)
    week_ms = sum(each.total_ms for each in week)
    before = {each.fingerprint: each for each in week}
    found = []
    for each in day:
        usual = before.get(each.fingerprint)
        costly = CostlyQuery(
            stats=each,
            share=each.total_ms / day_ms,
            usual_share=usual.total_ms / week_ms if usual else 0.0,
            usual_average_ms=usual.average_ms if usual else None,
        )
        heavy = (
            costly.share >= HEAVY_SHARE
            and each.total_ms >= HEAVY_MS
            and costly.share >= SHARE_GROWTH * costly.usual_share
        )
        slower = (
            usual is not None
            and each.average_ms >= SLOWER_RATIO * usual.average_ms
            and each.average_ms >= SLOWER_AVERAGE_MS
            and each.total_ms >= SLOWER_MS
        )
        if each.runs >= MIN_RUNS and (heavy or slower):
            found.append(costly)
    return sorted(found, key=lambda costly: costly.stats.total_ms, reverse=True)


def _query_lines(costly: CostlyQuery) -> str:
    stats = costly.stats
    usual = (
        "new this week"
        if costly.usual_average_ms is None
        else f"usually {costly.usual_share:.0%} and {costly.usual_average_ms:.0f} ms"
    )
    return (
        f"• *{costly.share:.0%} of the day's query time*, {stats.average_ms:.0f} ms a run,"
        f" {stats.runs:,} runs ({usual})\n"
        f"```{stats.sql[:SQL_SHOWN]}```"
        f"`pscale insights queries samples gaia main {stats.fingerprint} --keyspace postgres.public`"
    )


def costly_message(costly: Sequence[CostlyQuery]) -> str:
    """Render the alert for the queries that got costly."""
    return "\n".join(
        [
            "*A database query got costly yesterday*",
            *map(_query_lines, costly),
            "_Look at what shipped that day. The command lists its slowest runs and when they ran._",
        ]
    )
