"""A user's connector runs: only so many at once, and every run charged the seconds it took."""

import asyncio
from collections.abc import AsyncGenerator, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest

from app.api.v1.middleware.tiered_rate_limiter import RateLimitExceededException
from app.config.settings import settings
from app.constants.connectors import CONNECTOR_RUNNING_KEY_PREFIX
from app.db.redis import redis_cache
from app.models.connector_models import ConnectorKind
from app.models.payment_models import PlanType
from app.services.connectors.limits import (
    CONNECTOR_RUNNER_SECONDS_TOTAL,
    ConnectorBusyError,
    ConnectorRuntimeSpentError,
    create_connector_runner_series,
    metered_login,
    metered_run,
    runner_slot,
)
from app.services.connectors.runner import (
    LoginSession,
    RunnerKind,
    RunOutcome,
    RunRequest,
    RunResult,
)
from shared.py.analytics import UserId
from tests.helpers import last_await

MODULE = "app.services.connectors.limits"
USER_ID = "507f1f77bcf86cd799439011"
OTHER_USER = "507f1f77bcf86cd799439012"
_KEY = f"{CONNECTOR_RUNNING_KEY_PREFIX}:{USER_ID}"

pytestmark = pytest.mark.usefixtures("fake_redis")


@pytest.fixture(autouse=True)
def seams() -> Iterator[MagicMock]:
    """Record the limit-hit event and quiet the log; yields the capture."""
    with patch(f"{MODULE}.capture_limit_hit") as captured, patch(f"{MODULE}.log"):
        yield captured


def _request(timeout_seconds: int = 90) -> RunRequest:
    return RunRequest(
        install=(), install_hosts=(), call_hosts=(), argv=("true",), timeout_seconds=timeout_seconds
    )


class _Runner:
    kind = RunnerKind.DOCKER

    def __init__(self, duration_ms: int) -> None:
        self.duration_ms = duration_ms
        self.held_during_run: int | None = None

    async def run(self, request: RunRequest) -> RunResult:
        self.held_during_run = len(await redis_cache.client.hgetall(_KEY))
        return RunResult(RunOutcome.OK, 0, "", "", duration_ms=self.duration_ms)

    def login(self, request: RunRequest) -> AbstractAsyncContextManager[LoginSession]:
        raise NotImplementedError


async def _held() -> dict[str, str]:
    return await redis_cache.client.hgetall(_KEY)


async def test_a_free_user_runs_one_call_at_a_time_and_is_told_so(seams: MagicMock) -> None:
    async with runner_slot(USER_ID, PlanType.FREE, 390):
        with pytest.raises(ConnectorBusyError) as refused:
            async with runner_slot(USER_ID, PlanType.FREE, 390):
                pytest.fail("the second run never starts")

    assert str(refused.value) == (
        "1 connector call already running, the most this plan runs at once. "
        "Wait for one to finish, then try again."
    )
    assert refused.value.limit == 1
    seams.assert_called_once_with(UserId(USER_ID), "connector_concurrent_runners", PlanType.FREE)


async def test_a_paid_user_runs_four_at_once_and_the_fifth_is_refused() -> None:
    async with (
        runner_slot(USER_ID, PlanType.PRO, 390),
        runner_slot(USER_ID, PlanType.PRO, 390),
        runner_slot(USER_ID, PlanType.PRO, 390),
        runner_slot(USER_ID, PlanType.PRO, 390),
    ):
        assert len(await _held()) == 4
        with pytest.raises(ConnectorBusyError) as refused:
            async with runner_slot(USER_ID, PlanType.PRO, 390):
                pytest.fail("the fifth run never starts")

    assert str(refused.value).startswith("4 connector calls already running")


async def test_a_slot_is_given_back_when_the_run_ends_or_fails() -> None:
    async with runner_slot(USER_ID, PlanType.FREE, 390):
        pass
    with pytest.raises(RuntimeError, match="boom"):
        async with runner_slot(USER_ID, PlanType.FREE, 390):
            raise RuntimeError("boom")

    assert await _held() == {}
    async with runner_slot(USER_ID, PlanType.FREE, 390):
        assert len(await _held()) == 1


async def test_one_users_runs_never_take_anothers_slot() -> None:
    async with runner_slot(USER_ID, PlanType.FREE, 390):
        async with runner_slot(OTHER_USER, PlanType.FREE, 390):
            assert len(await _held()) == 1


async def test_a_run_a_crashed_process_left_behind_frees_its_slot_once_its_lifetime_passed() -> (
    None
):
    now = time.time()
    await redis_cache.client.hset(_KEY, mapping={"3": str(now - 1), "0": str(now + 60)})

    with pytest.raises(ConnectorBusyError):
        async with runner_slot(USER_ID, PlanType.FREE, 390):
            pytest.fail("a live run still holds the slot")
    assert sorted(await _held()) == ["0"]

    await redis_cache.client.hset(_KEY, mapping={"0": str(now - 1)})
    async with runner_slot(USER_ID, PlanType.FREE, 390):
        assert len(await _held()) == 1


async def test_a_slot_is_held_for_the_runs_lifetime_and_the_key_expires_with_it() -> None:
    before = time.time()
    async with runner_slot(USER_ID, PlanType.FREE, 1200):
        (ends_at,) = (await _held()).values()
        ttl = await redis_cache.client.ttl(_KEY)

    assert before + 1200 <= float(ends_at) <= time.time() + 1200
    assert 1190 <= ttl <= 1200


@pytest.mark.parametrize(
    ("enforces", "dev_unlimited"), [(False, False), (True, True)], ids=["self-host", "dev"]
)
async def test_a_deployment_without_usage_limits_counts_runs_but_refuses_none(
    monkeypatch: pytest.MonkeyPatch, enforces: bool, dev_unlimited: bool, seams: MagicMock
) -> None:
    deployment = PropertyMock(return_value=MagicMock(enforces_usage_limits=enforces))
    monkeypatch.setattr(type(settings), "deployment", deployment)
    monkeypatch.setattr(settings, "DEV_UNLIMITED_RATE_LIMITS", dev_unlimited)

    async with runner_slot(USER_ID, PlanType.FREE, 390):
        async with runner_slot(USER_ID, PlanType.FREE, 390):
            assert len(await _held()) == 2

    seams.assert_not_called()


def _counted(runner: RunnerKind, kind: ConnectorKind) -> float:
    return CONNECTOR_RUNNER_SECONDS_TOTAL.labels(runner.value, kind.value)._value.get()


async def test_a_run_holds_a_slot_while_it_runs_and_is_charged_its_seconds_rounded_up() -> None:
    runner = _Runner(duration_ms=12_001)
    record = AsyncMock()
    before = _counted(RunnerKind.DOCKER, ConnectorKind.CLI)
    with (
        patch(
            f"{MODULE}.payment_service.get_cached_plan_type", AsyncMock(return_value=PlanType.PRO)
        ),
        patch(f"{MODULE}.tiered_limiter.record_usage", record),
    ):
        result = await metered_run(USER_ID, runner, ConnectorKind.CLI, _request())

    assert result.duration_ms == 12_001
    assert runner.held_during_run == 1
    assert await _held() == {}
    record.assert_awaited_once_with(USER_ID, "connector_runner_seconds", PlanType.PRO, 13)
    assert _counted(RunnerKind.DOCKER, ConnectorKind.CLI) - before == 13
    assert _counted(RunnerKind.E2B, ConnectorKind.CLI) == _counted(
        RunnerKind.E2B, ConnectorKind.CLI
    )


async def test_a_whole_second_is_charged_as_itself() -> None:
    record = AsyncMock()
    with (
        patch(
            f"{MODULE}.payment_service.get_cached_plan_type", AsyncMock(return_value=PlanType.FREE)
        ),
        patch(f"{MODULE}.tiered_limiter.record_usage", record),
    ):
        await metered_run(USER_ID, _Runner(duration_ms=3000), ConnectorKind.REST, _request())

    assert last_await(record).args[3] == 3


async def test_a_long_calls_slot_outlives_its_install_its_time_and_the_slack() -> None:
    seen: list[float] = []

    class _Peek(_Runner):
        async def run(self, request: RunRequest) -> RunResult:
            seen.extend(float(v) for v in (await _held()).values())
            return await super().run(request)

    started = time.time()
    with (
        patch(
            f"{MODULE}.payment_service.get_cached_plan_type", AsyncMock(return_value=PlanType.FREE)
        ),
        patch(f"{MODULE}.tiered_limiter.record_usage", AsyncMock()),
    ):
        await metered_run(USER_ID, _Peek(1), ConnectorKind.CLI, _request(timeout_seconds=900))

    assert started + 240 + 900 + 60 <= seen[0] <= time.time() + 240 + 900 + 60


async def test_a_refused_run_never_starts_and_is_charged_nothing() -> None:
    runner = _Runner(duration_ms=5000)
    record = AsyncMock()
    with (
        patch(
            f"{MODULE}.payment_service.get_cached_plan_type", AsyncMock(return_value=PlanType.FREE)
        ),
        patch(f"{MODULE}.tiered_limiter.record_usage", record),
    ):
        async with runner_slot(USER_ID, PlanType.FREE, 390):
            with pytest.raises(ConnectorBusyError):
                await metered_run(USER_ID, runner, ConnectorKind.CLI, _request())

    assert runner.held_during_run is None
    record.assert_not_awaited()


def test_every_runner_and_kind_has_a_series_from_the_start() -> None:
    CONNECTOR_RUNNER_SECONDS_TOTAL.clear()

    create_connector_runner_series()

    labelled = {
        tuple(sample.labels.values())
        for metric in CONNECTOR_RUNNER_SECONDS_TOTAL.collect()
        for sample in metric.samples
        if sample.name == "gaia_connector_runner_seconds_total"
    }
    assert labelled == {(r.value, k.value) for r in RunnerKind for k in ConnectorKind}


async def test_two_calls_started_together_cannot_both_take_a_free_users_one_slot() -> None:
    """Both read the hash before either writes: only the atomic claim keeps the second out."""
    entered: list[int] = []
    refused = asyncio.Event()

    async def hold(index: int) -> None:
        try:
            async with runner_slot(USER_ID, PlanType.FREE, 390):
                entered.append(index)
                await asyncio.wait_for(refused.wait(), timeout=5)
        except ConnectorBusyError:
            refused.set()
            raise

    results = await asyncio.gather(hold(1), hold(2), return_exceptions=True)

    assert len(entered) == 1
    assert sum(isinstance(result, ConnectorBusyError) for result in results) == 1


async def test_a_slot_whose_lifetime_ends_this_instant_is_already_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "time", lambda: 1_800_000_000.0)
    await redis_cache.client.hset(_KEY, mapping={"0": "1800000000.0"})

    async with runner_slot(USER_ID, PlanType.FREE, 390):
        assert await _held() == {"0": "1800000390.0"}


async def test_a_metered_run_is_the_named_users_on_their_own_plan_with_the_request_as_given() -> (
    None
):
    seen: list[RunRequest] = []
    both_running = asyncio.Event()

    class _Slow(_Runner):
        async def run(self, request: RunRequest) -> RunResult:
            seen.append(request)
            if len(seen) == 2:
                both_running.set()
            await asyncio.wait_for(both_running.wait(), timeout=5)
            return await super().run(request)

    plan_of = AsyncMock(return_value=PlanType.PRO)
    request = _request(timeout_seconds=120)
    with (
        patch(f"{MODULE}.payment_service.get_cached_plan_type", plan_of),
        patch(f"{MODULE}.tiered_limiter.record_usage", AsyncMock()),
    ):
        # Two at once: a paid plan's slots hold both, a free plan's one would refuse the second.
        await asyncio.gather(
            metered_run(USER_ID, _Slow(1), ConnectorKind.CLI, request),
            metered_run(USER_ID, _Slow(1), ConnectorKind.CLI, request),
        )

    assert seen == [request, request]
    assert [call.args for call in plan_of.await_args_list] == [(USER_ID,), (USER_ID,)]


class _LoginRunner(_Runner):
    def __init__(self, fail: bool = False) -> None:
        super().__init__(duration_ms=0)
        self.fail = fail
        self.started = False

    def login(self, request: RunRequest) -> AbstractAsyncContextManager[LoginSession]:
        runner = self

        @asynccontextmanager
        async def session() -> AsyncGenerator[LoginSession]:
            runner.started = True
            runner.held_during_run = len(await _held())
            yield MagicMock()
            if runner.fail:
                raise RuntimeError("login crashed")

        return session()


async def test_a_login_holds_a_slot_and_is_charged_its_wall_clock_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = iter([100.0, 107.2])
    monkeypatch.setattr(
        f"{MODULE}.time", SimpleNamespace(monotonic=lambda: next(clock), time=time.time)
    )
    runner = _LoginRunner()
    record = AsyncMock()
    before = _counted(RunnerKind.DOCKER, ConnectorKind.CLI)
    with (
        patch(
            f"{MODULE}.payment_service.get_cached_plan_type", AsyncMock(return_value=PlanType.PRO)
        ),
        patch(f"{MODULE}.tiered_limiter.record_usage", record),
    ):
        async with metered_login(USER_ID, runner, ConnectorKind.CLI, _request()):
            pass

    assert runner.held_during_run == 1
    assert await _held() == {}
    record.assert_awaited_once_with(USER_ID, "connector_runner_seconds", PlanType.PRO, 8)
    assert _counted(RunnerKind.DOCKER, ConnectorKind.CLI) - before == 8


async def test_a_login_that_crashes_still_gives_back_its_slot_and_is_charged() -> None:
    record = AsyncMock()
    with (
        patch(
            f"{MODULE}.payment_service.get_cached_plan_type", AsyncMock(return_value=PlanType.FREE)
        ),
        patch(f"{MODULE}.tiered_limiter.record_usage", record),
        pytest.raises(RuntimeError, match="login crashed"),
    ):
        async with metered_login(USER_ID, _LoginRunner(fail=True), ConnectorKind.CLI, _request()):
            pass

    assert await _held() == {}
    record.assert_awaited_once()


async def test_a_login_refused_for_want_of_a_slot_never_starts_and_is_charged_nothing() -> None:
    runner = _LoginRunner()
    record = AsyncMock()
    with (
        patch(
            f"{MODULE}.payment_service.get_cached_plan_type", AsyncMock(return_value=PlanType.FREE)
        ),
        patch(f"{MODULE}.tiered_limiter.record_usage", record),
    ):
        async with runner_slot(USER_ID, PlanType.FREE, 390):
            with pytest.raises(ConnectorBusyError):
                async with metered_login(USER_ID, runner, ConnectorKind.CLI, _request()):
                    pytest.fail("a busy plan starts no login")

    assert runner.started is False
    record.assert_not_awaited()


async def test_a_login_runs_on_the_named_users_own_plan_so_a_paid_user_runs_two_at_once() -> None:
    plan_of = AsyncMock(return_value=PlanType.PRO)
    with (
        patch(f"{MODULE}.payment_service.get_cached_plan_type", plan_of),
        patch(f"{MODULE}.tiered_limiter.record_usage", AsyncMock()),
    ):
        async with (
            metered_login(USER_ID, _LoginRunner(), ConnectorKind.CLI, _request()),
            metered_login(USER_ID, _LoginRunner(), ConnectorKind.CLI, _request()),
        ):
            assert len(await _held()) == 2

    plan_of.assert_awaited_with(USER_ID)


def _spent_window(reset: datetime | None) -> AsyncMock:
    return AsyncMock(
        side_effect=RateLimitExceededException("connector_runner_seconds", reset_time=reset)
    )


async def _start(path: str, runner: _LoginRunner) -> None:
    if path == "call":
        await metered_run(USER_ID, runner, ConnectorKind.CLI, _request())
        return
    async with metered_login(USER_ID, runner, ConnectorKind.CLI, _request()):
        pytest.fail("a spent window starts no login")


@pytest.mark.parametrize("path", ["call", "login"])
async def test_a_spent_runner_time_window_refuses_both_calls_and_logins_before_a_runner_starts(
    path: str, seams: MagicMock
) -> None:
    reset = datetime(2026, 12, 2, tzinfo=UTC)
    runner = _LoginRunner()
    with (
        patch(
            f"{MODULE}.payment_service.get_cached_plan_type", AsyncMock(return_value=PlanType.FREE)
        ),
        patch(f"{MODULE}.tiered_limiter.check_and_increment", _spent_window(reset)) as checked,
        patch(f"{MODULE}.tiered_limiter.record_usage", AsyncMock()) as record,
        pytest.raises(ConnectorRuntimeSpentError) as refused,
    ):
        await _start(path, runner)

    assert str(refused.value) == (
        "This plan's connector sandbox time is used up for now. "
        "It resets at 2026-12-02T00:00:00+00:00."
    )
    checked.assert_awaited_once_with(
        user_id=USER_ID,
        feature_key="connector_runner_seconds",
        user_plan=PlanType.FREE,
        amount=0,
    )
    # The limiter counts the hit itself, so nothing here counts it a second time.
    seams.assert_not_called()
    assert (refused.value.hit.reset_time, refused.value.plan) == (reset, PlanType.FREE)
    assert runner.started is False and runner.held_during_run is None
    assert await _held() == {}
    record.assert_not_awaited()


async def test_a_short_run_never_shortens_a_long_ones_hold_and_a_longer_one_extends_it() -> None:
    async with runner_slot(USER_ID, PlanType.PRO, 1200):
        async with runner_slot(USER_ID, PlanType.PRO, 60):
            kept = await redis_cache.client.ttl(_KEY)
        async with runner_slot(USER_ID, PlanType.PRO, 3000):
            extended = await redis_cache.client.ttl(_KEY)

    assert 1190 <= kept <= 1200
    assert 2990 <= extended <= 3000


async def test_a_run_past_its_lifetime_never_frees_the_slot_another_run_took() -> None:
    async with runner_slot(USER_ID, PlanType.FREE, 390):
        await redis_cache.client.hset(_KEY, mapping={"0": "9999999999.0"})

    assert await _held() == {"0": "9999999999.0"}
