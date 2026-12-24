"""The nightly count: which days it takes, in UTC, and what it reports."""

from __future__ import annotations

from datetime import date, datetime
from unittest.mock import AsyncMock, call, patch
from zoneinfo import ZoneInfo

import pytest
import time_machine

from app.workers.tasks import product_total_tasks
from app.workers.tasks.product_total_tasks import count_product_totals

#: Already the 25th here, still the 24th in UTC.
EARLY_MORNING_IN_INDIA = datetime(2026, 12, 25, 2, tzinfo=ZoneInfo("Asia/Kolkata"))
LAST_WEEK = [date(2026, 12, day) for day in range(17, 24)]

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("counted", "missing", "said"),
    [
        (LAST_WEEK[:-2], LAST_WEEK[-2:], "2026-12-22=3 2026-12-23=3"),
        ([], LAST_WEEK, " ".join(f"2026-12-{day}=3" for day in range(17, 24))),
        (LAST_WEEK, [], "nothing to count"),
    ],
)
async def test_the_finished_days_of_the_week_not_counted_yet_are(
    counted: list[date], missing: list[date], said: str
) -> None:
    totals = AsyncMock()
    totals.counted_days.return_value = set(counted)
    totals.count_day.return_value = 3
    with (
        patch.object(product_total_tasks, "daily_product_totals_repository", totals),
        time_machine.travel(EARLY_MORNING_IN_INDIA, tick=False),
    ):
        assert await count_product_totals({}) == said

    totals.counted_days.assert_awaited_once_with(LAST_WEEK)
    assert totals.count_day.await_args_list == [call(day) for day in missing]
