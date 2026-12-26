"""The activity heatmap's service layer: what get_activity does with the per-day usage the ledger reports.

The aggregation itself is proven against real Postgres in
tests/contracts/postgres/test_llm_calls_usage.py; everything inside usage_activity runs for real.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime
import time
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.db.redis import redis_cache
from app.db.repositories.llm_calls import DailyUsage, llm_calls_repository
from app.db.repositories.users import user_repository
from app.models.user_models import AccountDeletionState, UserDocument
from app.schemas.usage import BadgeTier
from app.services.usage_activity import (
    _TIER_META,
    _TIER_RANK_FRACTIONS,
    _record_tier,
    get_activity,
    sync_activity_tiers,
)
from app.utils.timezone import Timezone
from tests.helpers import last_await
from tests.user_document_factories import user_document_sample_values

USER = "user-activity-1"
TODAY = date(2026, 3, 4)
FROZEN = "2026-03-04T09:30:00+00:00"
UTC_ZONE = Timezone.utc()


def _row(day: date, **fields: int) -> DailyUsage:
    counters = {
        "count": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_tokens": 0,
        "reasoning_tokens": 0,
    }
    return DailyUsage(date=day, **{**counters, **fields})


@pytest.fixture(autouse=True)
def frozen_clock() -> Iterator[None]:
    """Pin datetime.now(UTC) so the window ends on a known day."""
    with time_machine.travel(FROZEN, tick=False):
        yield


@pytest.fixture
def rollups() -> Iterator[AsyncMock]:
    """Stub the activity read seam: the window's daily usage and the percentile inputs."""
    with (
        patch.object(llm_calls_repository, "daily_usage_since", AsyncMock(return_value=[])) as mock,
        patch.object(llm_calls_repository, "rank_thresholds", AsyncMock(return_value={})),
        patch.object(redis_cache, "redis", None),
    ):
        yield mock


@pytest.mark.unit
class TestGetActivity:
    async def test_reports_one_entry_per_day_ending_today(self, rollups: AsyncMock) -> None:
        result = await get_activity(USER, 3, UTC_ZONE)

        assert [day.date for day in result.days] == [
            date(2026, 3, 2),
            date(2026, 3, 3),
            date(2026, 3, 4),
        ]

    async def test_a_days_tokens_are_input_plus_output_only(self, rollups: AsyncMock) -> None:
        # Cached and reasoning tokens are reported so the input number is
        # explicable, but they are NOT added in — `tokens` matches how the
        # per-request ceiling counts them (input + output).
        rollups.return_value = [
            _row(
                TODAY,
                count=2,
                input_tokens=300,
                output_tokens=120,
                cached_tokens=50,
                reasoning_tokens=40,
            )
        ]

        today = (await get_activity(USER, 2, UTC_ZONE)).days[-1]

        assert today.tokens == 420
        assert today.input_tokens == 300
        assert today.output_tokens == 120
        assert today.cached_tokens == 50
        assert today.reasoning_tokens == 40

    async def test_a_day_with_no_usage_reports_zeros_rather_than_a_gap(
        self, rollups: AsyncMock
    ) -> None:
        rollups.return_value = [_row(TODAY, count=2, input_tokens=300, output_tokens=120)]

        quiet = (await get_activity(USER, 2, UTC_ZONE)).days[0]

        assert quiet.date == date(2026, 3, 3)
        assert (quiet.count, quiet.tokens, quiet.input_tokens, quiet.output_tokens) == (0, 0, 0, 0)
        assert (quiet.cached_tokens, quiet.reasoning_tokens) == (0, 0)

    async def test_totals_sum_the_whole_window(self, rollups: AsyncMock) -> None:
        rollups.return_value = [
            _row(date(2026, 3, 3), count=2, input_tokens=300, output_tokens=120),
            _row(TODAY, count=5, input_tokens=200, output_tokens=80),
        ]

        result = await get_activity(USER, 3, UTC_ZONE)

        assert result.total == 7
        assert result.total_tokens == 700

    async def test_the_window_is_read_for_this_user_from_the_first_day_shown(
        self, rollups: AsyncMock
    ) -> None:
        # Both arguments are load-bearing: the wrong user_id serves someone
        # else's activity, and the wrong start day silently truncates or
        # over-reads the grid the percentile is then computed from.
        await get_activity(USER, 2, UTC_ZONE)

        rollups.assert_any_await(USER, date(2026, 3, 3), UTC_ZONE)
        # The window is too short to reuse for the percentile total, so it is read again, for the same user.
        assert [read.args[0] for read in rollups.await_args_list] == [USER, USER]

    async def test_an_earned_tier_and_its_percentile_reach_the_response(
        self, rollups: AsyncMock
    ) -> None:
        # The badge is the whole point of the percentile pass — dropping it on
        # the way out leaves a user who earned gold seeing no badge at all.
        rollups.return_value = [_row(TODAY, count=100)]
        thresholds = {"p999": 1000.0, "p99": 90.0, "p90": 50.0, "p75": 10.0}

        with patch.object(
            llm_calls_repository, "rank_thresholds", AsyncMock(return_value=thresholds)
        ) as ranks:
            result = await get_activity(USER, 365, UTC_ZONE)

        assert result.tier == "gold"
        assert result.percentile == 99.0
        ranks.assert_awaited_once_with(
            date(2026, 2, 3), {"p999": 0.001, "p99": 0.01, "p90": 0.10, "p75": 0.25}
        )

    async def test_days_are_the_users_days_whatever_zone_the_server_runs_in(
        self, rollups: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """09:30 UTC on Mar 4 is still 23:30 on Mar 3 in Honolulu, so the grid ends on Mar 3."""
        honolulu = Timezone.parse_strict("Pacific/Honolulu")
        monkeypatch.setenv("TZ", "Asia/Kolkata")
        time.tzset()
        try:
            result = await get_activity(USER, 2, honolulu)
        finally:
            monkeypatch.undo()
            time.tzset()

        assert [day.date for day in result.days] == [date(2026, 3, 2), date(2026, 3, 3)]
        rollups.assert_any_await(USER, date(2026, 3, 2), honolulu)

    async def test_a_streak_counts_the_users_days(self, rollups: AsyncMock) -> None:
        rollups.return_value = [_row(date(2026, 3, 2), count=1), _row(date(2026, 3, 3), count=1)]

        result = await get_activity(USER, 5, Timezone.parse_strict("Pacific/Honolulu"))

        assert result.streak == 2

    async def test_a_row_predating_the_token_fields_contributes_its_count_and_zero_tokens(
        self, rollups: AsyncMock
    ) -> None:
        rollups.return_value = [_row(TODAY, count=4)]

        result = await get_activity(USER, 2, UTC_ZONE)

        assert result.total == 4
        assert result.total_tokens == 0

    async def test_a_streak_runs_back_from_today_over_active_days_only(
        self, rollups: AsyncMock
    ) -> None:
        rollups.return_value = [
            _row(date(2026, 3, 1), count=1),
            _row(date(2026, 3, 3), count=1),
            _row(TODAY, count=1),
        ]

        assert (await get_activity(USER, 5, UTC_ZONE)).streak == 2

    async def test_an_idle_today_does_not_break_the_streak_running_up_to_yesterday(
        self, rollups: AsyncMock
    ) -> None:
        rollups.return_value = [_row(date(2026, 3, 2), count=1), _row(date(2026, 3, 3), count=1)]

        assert (await get_activity(USER, 5, UTC_ZONE)).streak == 2

    async def test_a_zero_count_today_does_not_break_the_streak_running_up_to_yesterday(
        self, rollups: AsyncMock
    ) -> None:
        rollups.return_value = [_row(date(2026, 3, 3), count=1), _row(TODAY, count=0)]

        assert (await get_activity(USER, 5, UTC_ZONE)).streak == 1

    async def test_a_utc_window_of_exactly_the_percentile_span_reuses_its_total(
        self, rollups: AsyncMock
    ) -> None:
        rollups.return_value = [_row(TODAY, count=7)]

        await get_activity(USER, 30, UTC_ZONE)

        assert rollups.await_count == 1

    async def test_the_percentile_window_starts_on_a_utc_day_whatever_zone_the_server_runs_in(
        self, rollups: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """09:30 UTC on Mar 4 is Mar 3 in Honolulu, yet the thirty-day UTC window still starts Feb 3."""
        rollups.return_value = [_row(TODAY, count=100)]
        monkeypatch.setenv("TZ", "Pacific/Honolulu")
        time.tzset()
        try:
            with patch.object(
                llm_calls_repository, "rank_thresholds", AsyncMock(return_value={})
            ) as ranks:
                await get_activity(USER, 365, UTC_ZONE)
        finally:
            monkeypatch.undo()
            time.tzset()

        assert last_await(ranks).args[0] == date(2026, 2, 3)

    async def test_an_empty_window_is_a_zero_filled_grid(self, rollups: AsyncMock) -> None:
        result = await get_activity(USER, 4, UTC_ZONE)

        assert len(result.days) == 4
        assert all(day.count == 0 and day.tokens == 0 for day in result.days)
        assert (result.total, result.total_tokens, result.streak) == (0, 0, 0)
        assert result.percentile is None and result.tier is None


@pytest.mark.parametrize(
    ("tier", "replaceable"),
    [
        ("bronze", []),
        ("silver", ["bronze"]),
        ("gold", ["bronze", "silver"]),
        ("diamond", ["bronze", "silver", "gold"]),
    ],
)
async def test_a_tier_promotion_may_only_replace_a_weaker_stored_tier(
    tier: BadgeTier, replaceable: list[str]
) -> None:
    with patch.object(
        user_repository, "record_activity_tier_promotion", AsyncMock(return_value=None)
    ) as promote:
        assert await _record_tier(USER, tier) is None

    promote.assert_awaited_once_with(USER, tier, replaceable)


@pytest.mark.parametrize(
    ("can_email", "left_on", "emailed", "asked"),
    [(True, True, 2, 2), (True, False, 0, 2), (False, True, 0, 0)],
    ids=["tips on", "tips off", "no email here"],
)
async def test_a_badge_counts_as_emailed_only_when_its_email_went(
    can_email: bool, left_on: bool, emailed: int, asked: int
) -> None:
    module = "app.services.usage_activity"
    promoted = UserDocument(id="507f1f77bcf86cd799439011", email="a@example.com", name="Alice")
    with (
        patch(
            f"{module}._percentile_thresholds",
            new=AsyncMock(return_value=dict.fromkeys(_TIER_RANK_FRACTIONS, 1.0)),
        ),
        patch.object(
            llm_calls_repository,
            "user_window_totals",
            new=AsyncMock(return_value=[(USER, 5), ("user-2", 5)]),
        ),
        patch.object(
            user_repository,
            "record_activity_tier_promotion",
            new=AsyncMock(return_value=promoted),
        ),
        patch(f"{module}.can_email_users", new=AsyncMock(return_value=can_email)),
        patch(f"{module}.send_badge_earned_email", new=AsyncMock(return_value=left_on)) as send,
    ):
        stats = await sync_activity_tiers()

    assert stats == {"scanned": 2, "promoted": 2, "emailed": emailed}
    assert send.await_count == asked


@pytest.mark.parametrize(
    ("send_emails", "is_leaving", "emailed"),
    [(True, False, 1), (False, False, 0), (True, True, 0)],
)
async def test_a_new_badge_is_emailed_unless_seeding_or_the_account_is_being_deleted(
    rollups: AsyncMock, send_emails: bool, is_leaving: bool, emailed: int
) -> None:
    deletion = AccountDeletionState(erase_after=datetime(2026, 3, 18, tzinfo=UTC))
    promoted = UserDocument.model_validate(user_document_sample_values()).model_copy(
        update={"deletion": deletion if is_leaving else None}
    )
    everyone_qualifies = {meta.threshold_key: 1.0 for meta in _TIER_META.values()}
    with (
        patch.object(
            llm_calls_repository, "rank_thresholds", AsyncMock(return_value=everyone_qualifies)
        ),
        patch.object(
            llm_calls_repository, "user_window_totals", AsyncMock(return_value=[(USER, 5)])
        ),
        patch.object(
            user_repository, "record_activity_tier_promotion", AsyncMock(return_value=promoted)
        ),
        patch("app.services.usage_activity.can_email_users", AsyncMock(return_value=True)),
        patch(
            "app.services.usage_activity.send_badge_earned_email", AsyncMock(return_value=True)
        ) as send,
    ):
        stats = await sync_activity_tiers(send_emails=send_emails)

    assert stats == {"scanned": 1, "promoted": 1, "emailed": emailed}
    assert send.await_count == emailed
