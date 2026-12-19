"""KNOWN: a request the month window refuses has already spent a day use (ledger entry).

Per-feature count limits: concurrent requests never take a counter past its limit, and a refusal is earned.

Rules: (1) a window's counter never exceeds its limit however the requests interleave; (2) a request
is refused only by a window whose counter has reached its limit; (3) the requests let through never
outnumber the monthly limit.

Why: parallel tabs must not buy extra paid uses, and a request must not be told "limit reached"
while the user still has uses left.

Code, one atomic step per await (apps/api/app/api/v1/middleware/tiered_rate_limiter.py):
  snap_day      :188 _snapshot_usage GET day counter; used >= limit -> refused (:200)
  snap_month    :188 same for the month counter
  commit_day    :248-265 WATCH day, GET (the gate), refuse when >= limit, else MULTI INCR EXEC; a
                counter changed since the WATCH makes EXEC raise WatchError and the loop starts over
  commit_month  the same on the month counter
Limits are the feature's (day 2, month 1 here: the smallest shape where the day window is
not the binding one, so the month check races).
"""

from typing import Literal

Req = Literal["a", "b"]
DAY_LIMIT = 2
MONTH_LIMIT = 1

day = 0
month = 0
phase: dict[str, str] = {"a": "snap_day", "b": "snap_day"}
refused_by: dict[str, str] = {"a": "", "b": ""}
passed = 0
wasted = 0
watched: dict[str, int] = {"a": 0, "b": 0}


def snap_day(req: Req) -> None:
    if phase[req] != "snap_day":
        return
    if day >= DAY_LIMIT:
        refused_by[req] = "day"
        phase[req] = "done"
        return
    phase[req] = "snap_month"


def snap_month(req: Req) -> None:
    if phase[req] != "snap_month":
        return
    if month >= MONTH_LIMIT:
        refused_by[req] = "month"
        phase[req] = "done"
        return
    watched[req] = day
    phase[req] = "commit_day"


def commit_day(req: Req) -> None:
    global day
    if phase[req] != "commit_day":
        return
    if day >= DAY_LIMIT:
        refused_by[req] = "day"
        phase[req] = "done"
        return
    if day != watched[req]:
        watched[req] = day
        return
    day += 1
    watched[req] = month
    phase[req] = "commit_month"


def commit_month(req: Req) -> None:
    global month, passed, wasted
    if phase[req] != "commit_month":
        return
    if month >= MONTH_LIMIT:
        refused_by[req] = "month"
        wasted += 1
        phase[req] = "done"
        return
    if month != watched[req]:
        watched[req] = month
        return
    month += 1
    passed += 1
    phase[req] = "done"


def counters_within_limits() -> bool:
    return day <= DAY_LIMIT and month <= MONTH_LIMIT


def refusal_is_earned() -> bool:
    for req in ("a", "b"):
        if refused_by[req] == "day" and day < DAY_LIMIT:
            return False
        if refused_by[req] == "month" and month < MONTH_LIMIT:
            return False
    return True


def passed_within_month_limit() -> bool:
    return passed <= MONTH_LIMIT


def refused_request_spends_nothing() -> bool:
    return wasted == 0
