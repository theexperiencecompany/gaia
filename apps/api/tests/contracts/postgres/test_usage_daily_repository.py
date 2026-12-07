"""UsageDailyRepository on real Postgres: the durable per-day usage rollup.

Billing data: the only per-day history of a user's spend and tokens, since the Redis budget
windows expire in about a day. An increment that lands in the wrong column books charged work as
free background COGS (or the reverse); two racing increments must both land.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.usage_daily import (
    TrueCostActuals,
    UsageDailyIncrement,
    UsageDailyRepository,
)

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"
THIRD = "6812f0b3c9a14e2b7d5a91ce"
DAY = date(2026, 3, 4)
_DAY_ROW = (
    "SELECT count, cost, input_tokens, output_tokens, cached_tokens, reasoning_tokens,"
    " aux_cost, aux_input_tokens, aux_output_tokens, aux_cached_tokens, aux_reasoning_tokens"
    " FROM usage_daily WHERE user_id = :user AND date = :day"
)

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> UsageDailyRepository:
    for user in (USER, OTHER, THIRD):
        await make_user(user)
    return UsageDailyRepository()


async def _rows(engine: AsyncEngine, sql: str, **params: object) -> list[tuple[object, ...]]:
    async with engine.begin() as connection:
        return [tuple(row) for row in (await connection.execute(text(sql), params)).fetchall()]


async def _day(engine: AsyncEngine, user: str = USER, day: date = DAY) -> tuple[object, ...]:
    [row] = await _rows(
        engine,
        _DAY_ROW,
        user=user,
        day=day,
    )
    return row


class TestIncrement:
    async def test_a_new_day_is_one_row_carrying_every_named_amount(self, repo, pg_engine):
        await repo.increment(
            USER,
            DAY,
            UsageDailyIncrement(
                count=1,
                cost=0.02,
                input_tokens=300,
                output_tokens=120,
                cached_tokens=50,
                reasoning_tokens=40,
            ),
        )

        assert await _day(pg_engine) == (1, pytest.approx(0.02), 300, 120, 50, 40, 0, 0, 0, 0, 0)

    async def test_accumulates_into_the_same_day_instead_of_replacing_it(self, repo, pg_engine):
        await repo.increment(
            USER, DAY, UsageDailyIncrement(count=1, cost=0.02, input_tokens=300, output_tokens=120)
        )
        await repo.increment(
            USER, DAY, UsageDailyIncrement(count=1, cost=0.03, input_tokens=200, output_tokens=80)
        )

        assert await _rows(pg_engine, "SELECT count(*) FROM usage_daily") == [(1,)]
        assert await _day(pg_engine) == (2, pytest.approx(0.05), 500, 200, 0, 0, 0, 0, 0, 0, 0)

    async def test_racing_increments_of_one_day_all_land(self, repo, pg_engine):
        await asyncio.gather(
            *(repo.increment(USER, DAY, UsageDailyIncrement(count=1, cost=0.01)) for _ in range(8))
        )

        assert await _rows(pg_engine, "SELECT count, cost FROM usage_daily") == [
            (8, pytest.approx(0.08))
        ]

    async def test_a_second_day_is_its_own_row(self, repo, pg_engine):
        await repo.increment(USER, DAY, UsageDailyIncrement(count=1, input_tokens=10))
        await repo.increment(USER, date(2026, 3, 5), UsageDailyIncrement(count=1, input_tokens=99))

        assert await _rows(pg_engine, "SELECT date, input_tokens FROM usage_daily ORDER BY 1") == [
            (DAY, 10),
            (date(2026, 3, 5), 99),
        ]

    async def test_an_all_zero_call_writes_no_row(self, repo, pg_engine):
        await repo.increment(USER, DAY, UsageDailyIncrement())

        assert await _rows(pg_engine, "SELECT count(*) FROM usage_daily") == [(0,)]

    async def test_auxiliary_work_lands_only_in_the_aux_columns(self, repo, pg_engine):
        await repo.increment(
            USER,
            DAY,
            UsageDailyIncrement(
                cost=0.02,
                input_tokens=300,
                output_tokens=120,
                cached_tokens=50,
                reasoning_tokens=40,
            ),
            charged=False,
        )

        assert await _day(pg_engine) == (0, 0, 0, 0, 0, 0, pytest.approx(0.02), 300, 120, 50, 40)

    async def test_charged_and_auxiliary_work_on_the_same_day_stay_separate(self, repo, pg_engine):
        await repo.increment(
            USER, DAY, UsageDailyIncrement(cost=0.02, input_tokens=300, reasoning_tokens=40)
        )
        await repo.increment(
            USER,
            DAY,
            UsageDailyIncrement(cost=0.05, input_tokens=900, reasoning_tokens=7),
            charged=False,
        )

        assert await _day(pg_engine) == (
            0,
            pytest.approx(0.02),
            300,
            0,
            0,
            40,
            pytest.approx(0.05),
            900,
            0,
            0,
            7,
        )


class TestReads:
    async def test_rollups_since_keeps_the_boundary_day_and_drops_the_one_before(self, repo):
        for day, tokens in ((date(2026, 3, 2), 1), (date(2026, 3, 3), 2), (date(2026, 3, 4), 3)):
            await repo.increment(USER, day, UsageDailyIncrement(count=1, input_tokens=tokens))

        rows = await repo.rollups_since(USER, date(2026, 3, 3))

        assert [(row.date, row.input_tokens) for row in rows] == [
            (date(2026, 3, 3), 2),
            (date(2026, 3, 4), 3),
        ]

    async def test_rollups_since_is_scoped_to_the_asking_user(self, repo):
        await repo.increment(USER, DAY, UsageDailyIncrement(count=1, input_tokens=5))
        await repo.increment(OTHER, DAY, UsageDailyIncrement(count=9, input_tokens=900))

        (row,) = await repo.rollups_since(USER, DAY)

        assert (row.user_id, row.count, row.input_tokens) == (USER, 1, 5)

    async def test_counts_since_projects_the_window_down_to_date_to_count(self, repo):
        await repo.increment(USER, date(2026, 3, 3), UsageDailyIncrement(count=2, input_tokens=300))
        await repo.increment(USER, date(2026, 3, 4), UsageDailyIncrement(count=5, input_tokens=700))

        assert await repo.counts_since(USER, date(2026, 3, 3)) == {
            date(2026, 3, 3): 2,
            date(2026, 3, 4): 5,
        }

    async def test_a_day_with_spend_but_no_metered_action_counts_zero(self, repo):
        await repo.increment(
            USER, DAY, UsageDailyIncrement(cost=0.04, input_tokens=800), charged=False
        )

        assert await repo.counts_since(USER, DAY) == {DAY: 0}

    async def test_user_window_totals_sum_each_users_counts_from_the_window_start(self, repo):
        await repo.increment(USER, date(2026, 3, 2), UsageDailyIncrement(count=50))
        await repo.increment(USER, date(2026, 3, 3), UsageDailyIncrement(count=2))
        await repo.increment(USER, date(2026, 3, 4), UsageDailyIncrement(count=3))
        await repo.increment(OTHER, date(2026, 3, 4), UsageDailyIncrement(count=7))

        assert sorted(await repo.user_window_totals(date(2026, 3, 3))) == [(USER, 5), (OTHER, 7)]


class TestRankThresholds:
    async def test_each_fraction_reads_the_total_at_its_rank_from_the_top(self, repo):
        for user, count in ((USER, 30), (OTHER, 20), (THIRD, 10)):
            await repo.increment(user, DAY, UsageDailyIncrement(count=count))
        await repo.increment(USER, date(2026, 3, 1), UsageDailyIncrement(count=500))

        thresholds = await repo.rank_thresholds(
            date(2026, 3, 2), {"top": 0.0, "third": 0.34, "half": 0.5, "all": 1.0}
        )

        # ceil(f * 3) - 1 over [30, 20, 10]: 0 -> 30, 0.34 -> 20, 0.5 -> 20, 1.0 -> 10.
        assert thresholds == {"top": 30.0, "third": 20.0, "half": 20.0, "all": 10.0}

    async def test_an_empty_window_has_no_thresholds(self, repo):
        await repo.increment(USER, date(2026, 3, 1), UsageDailyIncrement(count=5))

        assert await repo.rank_thresholds(date(2026, 3, 2), {"top": 0.1}) == {}


class TestApplyTrueCost:
    async def test_the_reconstructed_spend_never_reaches_the_booked_spend(self, repo, pg_engine):
        await repo.increment(USER, DAY, UsageDailyIncrement(count=3, cost=0.02))
        await repo.increment(USER, DAY, UsageDailyIncrement(cost=0.01), charged=False)
        at = datetime(2026, 12, 2, tzinfo=UTC)

        stamped = await repo.apply_true_cost(
            USER,
            DAY,
            TrueCostActuals(
                cost_actual=4.2,
                aux_cost_actual=0.3,
                coverage=1.0,
                provider_mix={"OpenAI": 4.5},
                at=at,
            ),
        )

        assert stamped
        assert await _rows(
            pg_engine,
            "SELECT cost, aux_cost, cost_actual, aux_cost_actual, cost_actual_coverage,"
            " cost_actual_provider_mix, cost_actual_at FROM usage_daily",
        ) == [(pytest.approx(0.02), pytest.approx(0.01), 4.2, 0.3, 1.0, {"OpenAI": 4.5}, at)]

    async def test_a_day_that_was_never_metered_gets_no_row(self, repo, pg_engine):
        actuals = TrueCostActuals(
            cost_actual=1.0,
            aux_cost_actual=0.0,
            coverage=1.0,
            provider_mix={},
            at=datetime(2026, 12, 2, tzinfo=UTC),
        )

        assert not await repo.apply_true_cost(USER, DAY, actuals)
        assert await _rows(pg_engine, "SELECT count(*) FROM usage_daily") == [(0,)]
