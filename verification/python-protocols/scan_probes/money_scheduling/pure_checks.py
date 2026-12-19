"""Pure-function probes, no services: DST-safe daily fires and the allowance reset day.

reminders.nonexistent_local_time_fires_once: every zone with a 2026 transition, every daily HH:00 and HH:30
cron (HH in 22-04, where transitions land), five days around the transition: consecutive fires 22 to 26 hours apart, so no day lost or doubled.
limits.monthly_reset_matches_docs: the reset instant a Pro user's monthly allowance gets, against the docs'
"Monthly limits reset on the first of the month" (docs/guides/usage-subscription.mdx:29).
Run: cd apps/api && PYTHONPATH=. uv run --frozen --group backend python <this file>
"""

from datetime import UTC, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo, available_timezones

from app.config.rate_limits import RateLimitPeriod, billing_month_window, get_reset_time
from app.utils.cron_utils import get_next_run_time
from app.utils.timezone import Timezone

YEAR_START, YEAR_END = datetime(2026, 1, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC)


def transitions(zone: str) -> list[datetime]:
    """UTC instants in 2026 where the zone's offset changes (hourly scan, then the minute)."""
    tz, found, t = ZoneInfo(zone), [], YEAR_START
    previous = t.astimezone(tz).utcoffset()
    while t < YEAR_END:
        t += timedelta(hours=1)
        now = t.astimezone(tz).utcoffset()
        if now != previous:
            found.append(t)
            previous = now
    return found


def fire_gaps_hours(zone: str, cron: str, around: datetime) -> list[float]:
    """Hours between consecutive daily fires over the days around a transition."""
    fires, base, stop = [], around - timedelta(days=3), around + timedelta(days=3)
    while (base := get_next_run_time(cron, base, Timezone.parse_strict(zone))) <= stop:
        fires.append(base)
    return [(b - a).total_seconds() / 3600 for a, b in pairwise(fires)]


def dst_sweep() -> int:
    zones = [
        z
        for z in sorted(available_timezones())
        if "/" in z and not z.startswith(("Etc", "posix", "right"))
    ]
    checked, bad = 0, []
    for zone in zones:
        for moment in transitions(zone):
            for hour in (0, 1, 2, 3, 4, 22, 23):
                for minute in (0, 30):
                    cron = f"{minute} {hour} * * *"
                    gaps = fire_gaps_hours(zone, cron, moment)
                    checked += 1
                    # A skipped hour moves that day's fire to the shifted instant; never a day lost or doubled.
                    if len(gaps) < 4 or any(not 22 <= gap <= 26 for gap in gaps):
                        bad.append((zone, cron, [round(g, 2) for g in gaps]))
    print(
        f"daily-cron sweep: {checked} (zone, transition, cron) cases, {len(bad)} with a day lost or doubled"
    )
    for case in bad[:10]:
        print("  ", case)
    return len(bad)


def docs_reset() -> None:
    now = datetime(2026, 12, 19, 12, tzinfo=UTC)
    _, billing_reset = billing_month_window(17, now)
    _, calendar_reset = billing_month_window(None, now)
    print(
        f"Pro allowance reset for billing day 17 on 2026-12-19: {billing_reset:%Y-%m-%d}; no billing day: {calendar_reset:%Y-%m-%d}"
    )
    print(
        f"count-limit monthly reset today (get_reset_time MONTH): {get_reset_time(RateLimitPeriod.MONTH):%Y-%m-%d}"
    )


if __name__ == "__main__":
    docs_reset()
    raise SystemExit(1 if dst_sweep() else 0)
