"""The Pro allowance month: billing_month_window, apps/api/app/config/rate_limits.py:438.

Rule: the window that holds now starts at or before now, resets after now, lasts 28 to 31 days,
and starts on the billing day (or the month's last day when the month is shorter).
Why: a window that misses now meters a Pro user against the wrong month, so the monthly
allowance resets early, late, or never. Callers pass billing_day from a subscription
date's .day (1-31, payment_service._billing_day) and now = datetime.now(UTC).
"""

from calendar import monthrange
from datetime import UTC, datetime, timedelta

from app.config.rate_limits import billing_month_window


def billing_window_holds_now(
    billing_day: int, year: int, month: int, day: int, hour: int, minute: int
) -> None:
    """Check a billing-day window contains now and runs one billing month."""
    assert 1 <= billing_day <= 31
    assert 2000 <= year <= 2100
    assert 1 <= month <= 12
    assert 1 <= day <= monthrange(year, month)[1]
    assert 0 <= hour <= 23
    assert 0 <= minute <= 59
    now = datetime(year, month, day, hour, minute, tzinfo=UTC)
    key, reset = billing_month_window(billing_day, now)
    # Read by hand: CrossHair cannot parse the strptime of Python 3.15.
    start = datetime(int(key[:4]), int(key[4:6]), int(key[6:]), tzinfo=UTC)
    assert start <= now < reset
    assert timedelta(days=28) <= reset - start <= timedelta(days=31)
    assert start.day == min(billing_day, monthrange(start.year, start.month)[1])
    assert reset.day == min(billing_day, monthrange(reset.year, reset.month)[1])


def calendar_window_holds_now(year: int, month: int, day: int, hour: int) -> None:
    """Check that without a billing day the window is the calendar month, reset on the next 1st."""
    assert 2000 <= year <= 2100
    assert 1 <= month <= 12
    assert 1 <= day <= monthrange(year, month)[1]
    assert 0 <= hour <= 23
    now = datetime(year, month, day, hour, tzinfo=UTC)
    key, reset = billing_month_window(None, now)
    assert key == f"{year:04d}{month:02d}"
    assert reset.day == 1
    assert now < reset <= now + timedelta(days=31)
