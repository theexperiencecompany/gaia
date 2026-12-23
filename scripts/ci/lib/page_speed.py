"""Real visitors' page loads behind analytics.py page-speed: what PostHog holds, whether it got worse, what to say.

The measure is LCP, when a page's main content is on screen, which posthog-js
sends in $web_vitals. Both windows count each country alike: a week with
more visitors from far away is not a slower site.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import re

RECENT_DAYS = 7
BASELINE_DAYS = 28
# Fewer loads than this in a week say nothing about an area.
MIN_LOADS = 30
# A country timed less often than this before has no speed to compare its week with.
MIN_COUNTRY_BASELINE = 5
# Both must hold: 30% of a fast page is nothing a person notices.
WORSE_RATIO = 1.3
WORSE_MS = 500
AREA_NAMES = {"app": "App pages", "site": "Website pages"}
# HogQL's own cap on returned rows; a result this long may be cut, so it is refused.
ROW_CAP = 50_000

QUERY = """
SELECT if(match(toString(properties.$pathname), {app_paths}), 'app', 'site') AS area,
    coalesce(toString(properties.$geoip_country_code), '') AS country,
    dateDiff('second', timestamp, now()) / 86400 AS age_days,
    toFloat(properties.$web_vitals_LCP_value) AS lcp
FROM events
WHERE event = '$web_vitals'
    AND properties.$host = {host}
    AND properties.$web_vitals_LCP_value IS NOT NULL
    AND timestamp > now() - toIntervalDay({days})
LIMIT 50000
"""


def query_values(host: str, route_folders: Iterable[str]) -> dict[str, str | int]:
    """Fill QUERY's placeholders; an app page is one under a route folder of the app."""
    return {
        "host": host,
        "app_paths": f"^/({'|'.join(sorted(map(re.escape, route_folders)))})(/|$)",
        "days": RECENT_DAYS + BASELINE_DAYS,
    }


@dataclass(frozen=True)
class Load:
    """One page load a visitor's browser timed."""

    area: str
    country: str
    age_days: float
    lcp_ms: float


@dataclass(frozen=True)
class AreaSpeed:
    """One area's 75th percentile load time in ms, now and before."""

    area: str
    recent_ms: float
    baseline_ms: float

    @property
    def worse(self) -> bool:
        """Say whether the slowdown is one a visitor would notice."""
        return (
            self.recent_ms >= self.baseline_ms * WORSE_RATIO
            and self.recent_ms - self.baseline_ms >= WORSE_MS
        )


def loads_from_rows(rows: Sequence[Sequence[object]]) -> list[Load]:
    """Read QUERY's rows; raise when the result may have been cut at the row cap."""
    if len(rows) >= ROW_CAP:
        raise ValueError(f"page speed query returned {len(rows)} rows, at HogQL's cap")
    return [Load(str(a), str(c), float(str(age)), float(str(ms))) for a, c, age, ms in rows]


def _p75(weighted: Iterable[tuple[float, float]]) -> float:
    """Return the value below which three quarters of the (value, weight) pairs' weight lies."""
    ordered = sorted(weighted)
    target = 0.75 * sum(weight for _, weight in ordered)
    reached = 0.0
    for value, weight in ordered:
        reached += weight
        if reached >= target:
            return value
    raise ValueError("no load times to rank")


def area_speed(area: str, loads: Iterable[Load]) -> AreaSpeed | None:
    """Compare the area's last days with the weeks before; None when too few visitors were timed.

    The weeks before are weighted to this week's mix of countries.
    """
    recent: dict[str, list[float]] = defaultdict(list)
    baseline: dict[str, list[float]] = defaultdict(list)
    for load in loads:
        if load.area == area and load.age_days <= RECENT_DAYS + BASELINE_DAYS:
            window = recent if load.age_days <= RECENT_DAYS else baseline
            window[load.country].append(load.lcp_ms)
    countries = [name for name in recent if len(baseline[name]) >= MIN_COUNTRY_BASELINE]
    if sum(len(recent[name]) for name in countries) < MIN_LOADS:
        return None
    return AreaSpeed(
        area,
        recent_ms=_p75((ms, 1.0) for name in countries for ms in recent[name]),
        baseline_ms=_p75(
            (ms, len(recent[name]) / len(baseline[name]))
            for name in countries
            for ms in baseline[name]
        ),
    )


def speed_line(speed: AreaSpeed) -> str:
    """Render one area's change, in seconds."""
    return (
        f"{AREA_NAMES[speed.area]}: {speed.baseline_ms / 1000:.1f} s before,"
        f" {speed.recent_ms / 1000:.1f} s now"
    )


def slower_message(slower: Sequence[AreaSpeed], host: str) -> str:
    """Render the alert for the areas that got slower."""
    return "\n".join(
        [
            f"*{host} got slower for real visitors*",
            *(f"• {speed_line(speed)}" for speed in slower),
            f"_Time until a page's main content shows, for the slowest quarter of loads: the last"
            f" {RECENT_DAYS} days against the {BASELINE_DAYS} days before, with the same mix of countries."
            " Look at what the web deploys of those days changed._",
        ]
    )
