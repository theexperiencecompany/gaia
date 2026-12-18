"""Unit tests for tracked_todo recurrence + timezone resolution.

Covers the recently-refactored timezone code paths in
app.workers.tasks.tracked_todo_tasks:

- next_occurrence now evaluates cron in recurrence_tz via the
  canonical get_next_run_time, parsing the zone with Timezone.parse so a
  stored ±HH:MM offset no longer crashes ZoneInfo and silently falls
  back to UTC (the regression this fix closed).
- _load_user_with_tz resolves the user's home zone via Timezone.parse
  and falls back to Timezone.utc() on a missing user or exception.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
import time_machine

from app.models.user_models import AuthenticatedUser
from app.services.todos.open_state import next_occurrence
from app.utils import auth_utils
from app.utils.timezone import Timezone
from app.workers.tasks.tracked_todo_tasks import _load_user_with_tz


def _user_context(*, timezone: str | None) -> Callable[[str], AuthenticatedUser]:
    """Build the user load_user_context returns for whichever user id it is asked for."""
    return lambda user_id: AuthenticatedUser(user_id=user_id, timezone=timezone)


KOLKATA = ZoneInfo("Asia/Kolkata")
LOAD_USER = "app.utils.auth_utils.load_user_context"


# ---------------------------------------------------------------------------
# next_occurrence
# ---------------------------------------------------------------------------


class TestComputeNextRun:
    @pytest.mark.regression
    @time_machine.travel(datetime(2026, 11, 1, 6, 10, tzinfo=UTC), tick=False)
    def test_a_daily_run_in_the_repeated_dst_hour_is_after_now(self):
        anchor = datetime(2026, 10, 31, 5, 30, tzinfo=UTC)

        next_run = next_occurrence("daily", "America/New_York", anchor=anchor)

        assert next_run == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)

    @pytest.mark.parametrize(
        ("now", "expected"),
        [
            (datetime(2026, 11, 1, 5, 30, tzinfo=UTC), datetime(2026, 11, 2, 6, 30, tzinfo=UTC)),
            (datetime(2026, 11, 1, 6, 0, tzinfo=UTC), datetime(2026, 11, 1, 6, 30, tzinfo=UTC)),
            (datetime(2026, 11, 1, 6, 30, tzinfo=UTC), datetime(2026, 11, 2, 6, 30, tzinfo=UTC)),
        ],
        ids=["at the first pass", "between the passes", "at the second pass"],
    )
    def test_the_repeated_dst_hour_is_decided_at_its_boundaries(self, now, expected):
        anchor = datetime(2026, 10, 31, 5, 30, tzinfo=UTC)

        with time_machine.travel(now, tick=False):
            next_run = next_occurrence("daily", "America/New_York", anchor=anchor)

        assert next_run == expected

    def test_offset_form_tz_does_not_crash_and_is_correct(self):
        """Regression: a stored +05:30 offset must resolve 9 AM IST to 03:30 UTC, not silently fall back to UTC."""
        next_run = next_occurrence("0 9 * * *", "+05:30")
        assert next_run is not None
        assert next_run.tzinfo is not None
        assert next_run.hour == 3
        assert next_run.minute == 30

    def test_iana_tz_matches_offset_equivalent(self):
        """Asia/Kolkata is the IANA name for the +05:30 offset above."""
        next_run = next_occurrence("0 9 * * *", "Asia/Kolkata")
        assert next_run is not None
        assert next_run.hour == 3
        assert next_run.minute == 30

    def test_no_tz_evaluates_in_utc(self):
        """No recurrence_tz -> cron interpreted in UTC, so 9 AM stays 09:00 UTC."""
        next_run = next_occurrence("0 9 * * *", None)
        assert next_run is not None
        assert next_run.hour == 9
        assert next_run.minute == 0

    def test_interval_shortcut_is_roughly_now_plus_one_hour(self):
        before = datetime.now(UTC)
        next_run = next_occurrence("every_1h")
        after = datetime.now(UTC)

        assert next_run is not None
        assert next_run.tzinfo is not None
        assert before + timedelta(hours=1) <= next_run <= after + timedelta(hours=1)

    def test_anchored_daily_preserves_local_time_of_day(self):
        """A past 08:00 IST anchor must recur strictly in the future, still reading as 08:00 in Asia/Kolkata."""
        anchor = datetime.now(KOLKATA).replace(
            hour=8, minute=0, second=0, microsecond=0
        ) - timedelta(days=3)

        next_run = next_occurrence("daily", "Asia/Kolkata", anchor=anchor)

        assert next_run is not None
        assert next_run.tzinfo is not None
        assert next_run > datetime.now(UTC)

        local = next_run.astimezone(KOLKATA)
        assert local.hour == 8
        assert local.minute == 0

    def test_unrecognised_recurrence_returns_none(self):
        assert next_occurrence("not-a-recurrence", "UTC") is None


# ---------------------------------------------------------------------------
# _load_user_with_tz
# ---------------------------------------------------------------------------


class TestLoadUserWithTz:
    async def test_offset_timezone_resolved(self):
        with patch(LOAD_USER, new=AsyncMock(side_effect=_user_context(timezone="+05:30"))):
            user_data, tz = await _load_user_with_tz("user1")

        assert isinstance(tz, Timezone)
        assert tz.value == "+05:30"
        assert user_data.user_id == "user1"

    async def test_iana_timezone_resolved(self):
        with patch(LOAD_USER, new=AsyncMock(side_effect=_user_context(timezone="Asia/Kolkata"))):
            _user_data, tz = await _load_user_with_tz("user1")

        assert tz.value == "Asia/Kolkata"

    async def test_missing_timezone_falls_back_to_utc(self):
        with patch(LOAD_USER, new=AsyncMock(side_effect=_user_context(timezone=None))):
            user_data, tz = await _load_user_with_tz("user1")

        assert tz.value == "UTC"
        assert user_data.user_id == "user1"

    @pytest.mark.regression
    async def test_a_missing_owner_is_refused_not_fabricated(self):
        with (
            patch(LOAD_USER, new=AsyncMock(return_value=None)),
            pytest.raises(auth_utils.OwnerNotFoundError),
        ):
            await _load_user_with_tz("user1")

    @pytest.mark.regression
    async def test_a_failed_load_propagates(self):
        with (
            patch(LOAD_USER, new=AsyncMock(side_effect=RuntimeError("DB down"))),
            pytest.raises(RuntimeError, match="DB down"),
        ):
            await _load_user_with_tz("user1")
