"""Real visitors' page loads behind analytics.py page-speed: what PostHog holds, whether it got worse, what to say.

The measure is LCP, when a page's main content is on screen, which posthog-js
sends in $web_vitals. Each country is compared with itself: a day with more
visitors from far away is not a slower site.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import re

RECENT_DAYS = 3
BASELINE_DAYS = 14
# Below this a country's 75th percentile moves on a handful of slow phones.
MIN_SAMPLES = 100
# Both must hold: 25% of a fast page is nothing a person notices.
WORSE_RATIO = 1.25
WORSE_MS = 400
AREA_NAMES = {"app": "App pages", "site": "Website pages"}

QUERY = """
SELECT area, country,
    countIf(recent) AS recent_loads,
    quantileIf(0.75)(lcp, recent) AS recent_p75,
    countIf(NOT recent) AS baseline_loads,
    quantileIf(0.75)(lcp, NOT recent) AS baseline_p75
FROM (
    SELECT if(match(toString(properties.$pathname), {app_paths}), 'app', 'site') AS area,
        coalesce(toString(properties.$geoip_country_code), '') AS country,
        toFloat(properties.$web_vitals_LCP_value) AS lcp,
        timestamp > now() - toIntervalDay({recent_days}) AS recent
    FROM events
    WHERE event = '$web_vitals'
        AND properties.$host = {host}
        AND properties.$web_vitals_LCP_value IS NOT NULL
        AND timestamp > now() - toIntervalDay({all_days})
)
GROUP BY area, country
HAVING recent_loads >= {min_loads} AND baseline_loads >= {min_loads}
ORDER BY area, recent_loads DESC
LIMIT 1000
"""


def query_values(host: str, route_folders: Iterable[str]) -> dict[str, str | int]:
    """Fill QUERY's placeholders; an app page is one under a route folder of the app."""
    return {
        "host": host,
        "app_paths": f"^/({'|'.join(sorted(map(re.escape, route_folders)))})(/|$)",
        "recent_days": RECENT_DAYS,
        "all_days": RECENT_DAYS + BASELINE_DAYS,
        "min_loads": MIN_SAMPLES,
    }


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


def speeds_from_rows(rows: Sequence[Sequence[object]]) -> list[AreaSpeed]:
    """Fold QUERY's rows into one speed per area."""
    by_area: dict[str, list[tuple[int, float, float]]] = {}
    for area, _country, loads, recent, _baseline_loads, baseline in rows:
        by_area.setdefault(str(area), []).append(
            (int(str(loads)), float(str(recent)), float(str(baseline)))
        )
    speeds = []
    for area, countries in sorted(by_area.items()):
        total = sum(loads for loads, _, _ in countries)
        speeds.append(
            AreaSpeed(
                area,
                sum(loads * recent for loads, recent, _ in countries) / total,
                sum(loads * baseline for loads, _, baseline in countries) / total,
            )
        )
    return speeds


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
