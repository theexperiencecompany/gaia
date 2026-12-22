"""Real visitors' page loads behind analytics.py page-speed: what PostHog holds, whether it got worse, what to say.

The measure is LCP, when a page's main content is on screen, which posthog-js
sends in $web_vitals. Each country is compared with itself: a week with more
visitors from far away is not a slower site.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import re
import statistics

RECENT_DAYS = 7
BASELINE_DAYS = 28
# A country with fewer loads than this in either window is judged with the other small ones.
MIN_LOADS = 30
OTHER_COUNTRIES = "other"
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
    """One area's load times in ms: each country's 75th percentile, weighted by its recent loads."""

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


@dataclass
class _Windows:
    """The load times of one group of visitors, before and now."""

    recent: list[float]
    baseline: list[float]

    @property
    def enough(self) -> bool:
        return min(len(self.recent), len(self.baseline)) >= MIN_LOADS


def loads_from_rows(rows: Sequence[Sequence[object]]) -> list[Load]:
    """Read QUERY's rows; raise when the result may have been cut at the row cap."""
    if len(rows) >= ROW_CAP:
        raise ValueError(f"page speed query returned {len(rows)} rows, at HogQL's cap")
    return [Load(str(a), str(c), float(str(age)), float(str(ms))) for a, c, age, ms in rows]


def _p75(values: Sequence[float]) -> float:
    return statistics.quantiles(values, n=4, method="inclusive")[2]


def area_speed(area: str, loads: Iterable[Load]) -> AreaSpeed | None:
    """Compare the area's last days with the weeks before; None when too few visitors were timed."""
    countries: dict[str, _Windows] = defaultdict(lambda: _Windows([], []))
    for load in loads:
        if load.area != area or load.age_days > RECENT_DAYS + BASELINE_DAYS:
            continue
        windows = countries[load.country]
        (windows.recent if load.age_days <= RECENT_DAYS else windows.baseline).append(load.lcp_ms)
    small = [name for name, windows in countries.items() if not windows.enough]
    other = _Windows([], [])
    for name in small:
        windows = countries.pop(name)
        other.recent += windows.recent
        other.baseline += windows.baseline
    if other.enough:
        countries[OTHER_COUNTRIES] = other
    if not countries:
        return None
    total = sum(len(windows.recent) for windows in countries.values())
    return AreaSpeed(
        area,
        sum(len(w.recent) * _p75(w.recent) for w in countries.values()) / total,
        sum(len(w.recent) * _p75(w.baseline) for w in countries.values()) / total,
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
            f" {RECENT_DAYS} days against the {BASELINE_DAYS} days before, country by country."
            " Look at what the web deploys of those days changed._",
        ]
    )
