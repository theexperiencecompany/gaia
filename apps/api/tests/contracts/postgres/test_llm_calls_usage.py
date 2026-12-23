"""Per-day usage as an aggregate over llm_calls on real Postgres (it replaced the usage_daily rollup).

The heatmap, the percentile badge and the last-active backfill read these sums, so a wrong
filter shows a user usage they never had, or hides usage they did. Most tests write ledger rows
and read the figure back; the metering test goes through the real seam so the ledger, the Redis
budget windows and the heatmap are checked against the same calls.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text
from tests.contracts.postgres.conftest import MakeUser
import time_machine

from app.config.rate_limits import RateLimitPeriod
from app.constants.chat import ConversationSource
from app.constants.llm import BackgroundCostChannel
from app.db.repositories.llm_calls import DailyUsage, LLMCallsRepository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.llm_call_models import LLMCallDocument
from app.services.cost_budget import get_cost
from app.services.llm_metering import LLMCallContext, TokenUsage, record_llm_call
from app.services.usage_activity import get_activity
from app.utils import background_tasks
from app.utils.timezone import Timezone

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"
THIRD = "6812f0b3c9a14e2b7d5a91ce"
DAY = date(2026, 3, 4)
NOON = datetime(2026, 3, 4, 12, 0, tzinfo=UTC)
UTC_ZONE = Timezone.utc()

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> LLMCallsRepository:
    for user in (USER, OTHER, THIRD):
        await make_user(user)
    return LLMCallsRepository()


def _call(user: str | None = USER, at: datetime = NOON, **overrides: object) -> LLMCallDocument:
    fields: dict[str, object] = {
        "created_at": at,
        "user_id": user,
        "agent_name": "comms_agent",
        "background": False,
        "charge_to_budget": True,
        "model_requested": "deepseek/deepseek-v4-flash",
        "input_tokens": 100,
        "output_tokens": 20,
        "cached_tokens": 10,
        "reasoning_tokens": 5,
        "cost_usd": 0.01,
        "cost_source": "table",
        "channel": "web",
    }
    fields.update(overrides)
    return LLMCallDocument.model_validate(fields)


async def _write(repo: LLMCallsRepository, *calls: LLMCallDocument) -> None:
    for call in calls:
        await repo.create(call)


class TestCauseSeq:
    async def test_the_log_seq_that_caused_a_call_round_trips(self, repo):
        stamped = await repo.create(_call(conversation_id="conv-1", cause_seq=12))
        outside_a_step = await repo.create(_call(conversation_id="conv-1"))

        assert stamped.cause_seq == 12
        assert outside_a_step.cause_seq is None


class TestDailyUsage:
    async def test_a_turn_with_many_model_calls_is_one_request_with_every_token_summed(self, repo):
        await _write(
            repo,
            _call(root_request_id="req-1"),
            _call(root_request_id="req-1"),
            _call(root_request_id="req-1"),
            _call(root_request_id="req-2"),
        )

        assert await repo.daily_usage_since(USER, DAY, UTC_ZONE) == [
            DailyUsage(
                date=DAY,
                count=2,
                input_tokens=400,
                output_tokens=80,
                cached_tokens=40,
                reasoning_tokens=20,
            )
        ]

    async def test_a_call_without_a_request_id_counts_as_its_own_request(self, repo):
        await _write(repo, _call(), _call())

        [day] = await repo.daily_usage_since(USER, DAY, UTC_ZONE)

        assert day.count == 2

    async def test_days_are_utc_days(self, repo):
        await _write(
            repo,
            _call(at=datetime(2026, 3, 4, 23, 59, 59, tzinfo=UTC)),
            _call(at=datetime(2026, 3, 5, 0, 0, 1, tzinfo=UTC)),
        )

        days = await repo.daily_usage_since(USER, DAY, UTC_ZONE)

        assert [(day.date, day.count) for day in days] == [(DAY, 1), (DAY + timedelta(days=1), 1)]

    @pytest.mark.parametrize("zone", ["+05:30", "Asia/Kolkata"])
    async def test_days_are_the_users_local_days(self, repo, zone):
        """22:30 and 01:30 in Kolkata; a '+05:30' read the POSIX way would put both on Mar 4."""
        await _write(
            repo,
            _call(at=datetime(2026, 3, 4, 17, 0, tzinfo=UTC)),
            _call(at=datetime(2026, 3, 4, 20, 0, tzinfo=UTC)),
        )

        days = await repo.daily_usage_since(USER, DAY, Timezone.parse_strict(zone))

        assert [(day.date, day.count) for day in days] == [(DAY, 1), (DAY + timedelta(days=1), 1)]

    async def test_the_window_opens_at_the_users_local_midnight(self, repo):
        await _write(
            repo,
            _call(at=datetime(2026, 3, 3, 18, 29, tzinfo=UTC)),
            _call(at=datetime(2026, 3, 3, 18, 30, tzinfo=UTC)),
        )

        [day] = await repo.daily_usage_since(USER, DAY, Timezone.parse_strict("Asia/Kolkata"))

        assert (day.date, day.count) == (DAY, 1)

    async def test_the_window_starts_at_the_first_day_inclusive(self, repo):
        await _write(
            repo,
            _call(at=datetime(2026, 3, 3, 23, 59, tzinfo=UTC)),
            _call(at=datetime(2026, 3, 4, 0, 0, tzinfo=UTC)),
        )

        [day] = await repo.daily_usage_since(USER, DAY, UTC_ZONE)

        assert (day.date, day.count) == (DAY, 1)

    @pytest.mark.usefixtures("local_time_offset_from_utc")
    async def test_the_window_opens_at_utc_midnight_whatever_zone_the_worker_runs_in(self, repo):
        await _write(
            repo,
            _call(at=datetime(2026, 3, 3, 23, 59, tzinfo=UTC)),
            _call(at=datetime(2026, 3, 4, 0, 0, tzinfo=UTC)),
        )

        [day] = await repo.daily_usage_since(USER, DAY, UTC_ZONE)

        assert (day.date, day.count) == (DAY, 1)

    async def test_days_are_utc_days_whatever_zone_the_database_session_runs_in(
        self, repo, database_setting
    ):
        await database_setting("timezone", "Asia/Kolkata")
        await _write(repo, _call(at=datetime(2026, 3, 4, 20, 0, tzinfo=UTC)))

        [day] = await repo.daily_usage_since(USER, DAY, UTC_ZONE)

        assert day.date == DAY

    async def test_only_the_users_own_calls_count(self, repo):
        await _write(repo, _call(), _call(user=OTHER))

        [day] = await repo.daily_usage_since(USER, DAY, UTC_ZONE)

        assert day.count == 1
        assert day.input_tokens == 100

    async def test_uncharged_background_work_is_not_the_users_usage(self, repo):
        await _write(repo, _call(background=True, charge_to_budget=False, channel="background"))

        assert await repo.daily_usage_since(USER, DAY, UTC_ZONE) == []

    @pytest.mark.parametrize("channel", [*BackgroundCostChannel, "workflow_system"])
    async def test_a_run_nobody_started_burns_tokens_but_never_makes_the_user_active(
        self, repo, channel
    ):
        await _write(repo, _call(channel=str(channel)))

        [day] = await repo.daily_usage_since(USER, DAY, UTC_ZONE)

        assert (day.count, day.input_tokens) == (0, 100)

    async def test_a_call_with_no_channel_counts_as_a_request(self, repo):
        await _write(repo, _call(channel=None))

        [day] = await repo.daily_usage_since(USER, DAY, UTC_ZONE)

        assert day.count == 1


class TestCostSince:
    async def test_a_user_with_no_calls_has_spent_nothing(self, repo):
        assert await repo.cost_since(USER, NOON) == 0.0

    async def test_it_sums_only_the_users_calls_from_the_instant_on(self, repo):
        await _write(
            repo,
            _call(cost_usd=0.5),
            _call(cost_usd=0.25, at=NOON + timedelta(hours=1)),
            _call(cost_usd=0.125, at=NOON - timedelta(hours=1)),
            _call(user=OTHER, cost_usd=4.0),
        )

        assert await repo.cost_since(USER, NOON) == 0.75


class TestCrossUserFigures:
    @pytest.fixture(autouse=True)
    async def _three_users(self, repo: LLMCallsRepository) -> None:
        for user, requests in ((USER, 4), (OTHER, 2), (THIRD, 1)):
            await _write(repo, *(_call(user=user) for _ in range(requests)))
        await _write(repo, _call(user=THIRD, at=NOON - timedelta(days=40)))

    async def test_window_totals_sum_each_users_days_inside_the_window(self, repo):
        totals = dict(await repo.user_window_totals(DAY - timedelta(days=29)))

        assert totals == {USER: 4, OTHER: 2, THIRD: 1}

    async def test_a_user_with_only_unstarted_runs_is_not_in_the_ranking(self, repo, make_user):
        await make_user("6812f0b3c9a14e2b7d5a91cf")
        await _write(repo, _call(user="6812f0b3c9a14e2b7d5a91cf", channel="system"))

        totals = dict(await repo.user_window_totals(DAY))

        assert "6812f0b3c9a14e2b7d5a91cf" not in totals

    async def test_calls_with_no_user_are_nobodys_usage(self, repo):
        await _write(repo, _call(user=None), _call(user=None))

        totals = dict(await repo.user_window_totals(DAY))

        assert totals == {USER: 4, OTHER: 2, THIRD: 1}

    async def test_thresholds_are_the_total_at_each_rank_from_the_top(self, repo):
        thresholds = await repo.rank_thresholds(DAY, {"top": 0.01, "half": 0.5, "all": 1.0})

        assert thresholds == {"top": 4.0, "half": 2.0, "all": 1.0}

    async def test_no_usage_in_the_window_has_no_thresholds(self, repo):
        assert await repo.rank_thresholds(DAY + timedelta(days=1), {"top": 0.5}) == {}

    async def test_the_latest_active_day_ignores_runs_nobody_started(self, repo):
        await _write(
            repo,
            _call(at=datetime(2026, 3, 9, 8, tzinfo=UTC), channel="workflow"),
            _call(user=OTHER, at=datetime(2026, 3, 6, 8, tzinfo=UTC)),
        )

        latest = await repo.latest_active_days()

        assert latest == {USER: "2026-03-04", OTHER: "2026-03-06", THIRD: "2026-03-04"}

    async def test_the_latest_active_day_is_the_utc_day_whatever_zone_the_session_runs_in(
        self, repo
    ):
        await _write(repo, _call(at=datetime(2026, 3, 4, 20, tzinfo=UTC)))

        @unit_of_work
        async def in_tokyo_session() -> dict[str, str]:
            await current_unit().execute(text("SET LOCAL TIME ZONE 'Asia/Tokyo'"))
            return await repo.latest_active_days()

        assert (await in_tokyo_session())[USER] == "2026-03-04"

    async def test_the_latest_active_day_ignores_uncharged_and_userless_calls(self, repo):
        later = datetime(2026, 3, 9, 8, tzinfo=UTC)
        await _write(repo, _call(at=later, charge_to_budget=False), _call(user=None, at=later))

        latest = await repo.latest_active_days()

        assert latest == {USER: "2026-03-04", OTHER: "2026-03-04", THIRD: "2026-03-04"}


class TestAgainstTheBudgetWindows:
    async def test_one_metered_call_reads_the_same_in_the_ledger_the_budget_and_the_heatmap(
        self, repo
    ):
        """The seam writes the Redis windows and the ledger row from one priced call; the heatmap sums the row."""
        usage = TokenUsage(
            input_tokens=1200, output_tokens=300, cached_tokens=800, reasoning_tokens=40
        )
        context = LLMCallContext(
            agent_name="comms_agent",
            background=False,
            charge_to_budget=True,
            user_id=USER,
            channel=ConversationSource("web"),
        )
        with time_machine.travel(NOON, tick=False):
            for request in ("req-1", "req-1", "req-2"):
                await record_llm_call(
                    model_name="deepseek/deepseek-v4-flash",
                    usage=usage,
                    provider_cost=0.02,
                    context=replace(context, booked_request_id=request),
                )
            await asyncio.gather(*background_tasks._background_tasks)

            activity = await get_activity(USER, 2, UTC_ZONE)
            budget_spent = await get_cost(USER, RateLimitPeriod.DAY)
        ledger_spent = await repo.cost_since(USER, datetime(2026, 3, 4, tzinfo=UTC))

        today = activity.days[-1]
        assert (today.count, activity.total) == (2, 2)
        assert (today.input_tokens, today.output_tokens) == (3600, 900)
        assert (today.cached_tokens, today.reasoning_tokens) == (2400, 120)
        assert budget_spent == pytest.approx(0.06)
        assert ledger_spent == pytest.approx(budget_spent)
