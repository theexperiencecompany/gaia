"""The daily scout ceiling: what a learn books, and when one may start.

Redis is fakeredis behind the real singleton, so keys, increments and TTLs are real.
"""

from collections.abc import Iterator
from datetime import datetime
from zoneinfo import ZoneInfo

import fakeredis.aioredis
import pytest
from tests.factories import make_user_id
import time_machine

from app.config.rate_limits import RateLimitPeriod, get_daily_cost_budget_usd
from app.constants.scouts import (
    SCOUT_DAILY_COST_CEILING_USD,
    SCOUT_SPEND_MICROS_PER_USD,
    SCOUT_SPEND_TTL_SECONDS,
)
from app.db.redis import redis_cache
from app.models.payment_models import PlanType
from app.services.briefing.scouts.spend import ScoutSpend, start_learn
from app.services.cost_budget import _budget_key
from app.utils.errors import AppError

USER_ID = make_user_id()
# Still the 21st in New York, already the 22nd in UTC: the day key is UTC's.
_NOW = datetime(2026, 10, 21, 23, 0, tzinfo=ZoneInfo("America/New_York"))
_SPEND_KEY = f"scouts:spend:{USER_ID}:2026-10-22"

pytestmark = pytest.mark.usefixtures("today")


@pytest.fixture
def today() -> Iterator[None]:
    with time_machine.travel(_NOW, tick=False):
        yield


async def _spent_today(redis: fakeredis.aioredis.FakeRedis, usd: float) -> None:
    await redis.set(await _budget_key(USER_ID, RateLimitPeriod.DAY), str(usd))


async def _tally(redis: fakeredis.aioredis.FakeRedis) -> float:
    return int(await redis.get(_SPEND_KEY)) / SCOUT_SPEND_MICROS_PER_USD


def _micros(usd: float) -> str:
    return str(round(usd * SCOUT_SPEND_MICROS_PER_USD))


class TestBook:
    async def test_every_call_books_its_real_cost_into_the_tally(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        """Regression: a learn reserved $0.0125, cost $0.073, and the overrun skipped the next day's."""
        spend = await start_learn(USER_ID)
        assert spend is not None

        await spend.book(0.030)
        await spend.book(0.043)

        assert await _tally(fake_redis) == pytest.approx(0.073)
        assert await fake_redis.ttl(_SPEND_KEY) == SCOUT_SPEND_TTL_SECONDS

    @pytest.mark.usefixtures("fake_redis")
    async def test_a_learn_winds_down_before_its_next_call_would_pass_the_ceiling(self) -> None:
        spend = await start_learn(USER_ID)
        assert spend is not None

        await spend.book(SCOUT_DAILY_COST_CEILING_USD * 0.2)
        await spend.book(SCOUT_DAILY_COST_CEILING_USD * 0.25)
        assert spend.winding_down() is False
        await spend.book(SCOUT_DAILY_COST_CEILING_USD * 0.3)
        assert spend.winding_down() is True

    async def test_a_learn_counts_what_earlier_learns_spent_today(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await fake_redis.set(_SPEND_KEY, _micros(SCOUT_DAILY_COST_CEILING_USD * 0.9))
        spend = await start_learn(USER_ID)
        assert spend is not None

        await spend.book(SCOUT_DAILY_COST_CEILING_USD * 0.05)

        assert spend.winding_down() is True

    async def test_booking_never_touches_the_users_own_budget_window(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        spend = await start_learn(USER_ID)
        assert spend is not None

        await spend.book(0.04)

        assert await fake_redis.get(await _budget_key(USER_ID, RateLimitPeriod.DAY)) is None


class TestStart:
    async def test_a_user_with_no_scout_spend_today_may_learn_and_reserves_nothing(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        assert await start_learn(USER_ID) == ScoutSpend(_SPEND_KEY)
        assert await _tally(fake_redis) == 0

    async def test_a_tally_under_the_ceiling_may_still_learn(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await fake_redis.set(_SPEND_KEY, _micros(SCOUT_DAILY_COST_CEILING_USD - 0.001))

        assert await start_learn(USER_ID) is not None

    async def test_a_spent_ceiling_refuses_the_learn(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await fake_redis.set(_SPEND_KEY, _micros(SCOUT_DAILY_COST_CEILING_USD))

        assert await start_learn(USER_ID) is None

    async def test_yesterdays_spend_does_not_count(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await fake_redis.set(f"scouts:spend:{USER_ID}:2026-10-21", _micros(1))

        assert await start_learn(USER_ID) is not None

    async def test_the_users_own_spend_does_not_hold_scouts_back(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await _spent_today(fake_redis, get_daily_cost_budget_usd(PlanType.FREE))

        assert await start_learn(USER_ID) is not None


async def test_without_redis_the_ceiling_fails_loud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redis_cache, "redis", None)

    with pytest.raises(AppError) as raised:
        await start_learn(USER_ID)

    error = raised.value
    assert (error.message, error.why, error.fix) == (
        "scout spend cannot be read",
        "Redis is unavailable, so the daily scout ceiling cannot be enforced",
        "restore Redis; scouts learn again on the next brief",
    )
