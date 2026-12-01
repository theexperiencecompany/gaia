"""What a user's connector runs may cost: how many run at once, and the runner time each is charged.

Calls per day and month are the connector_calls feature and runner seconds the
connector_runner_seconds feature, both in app/config/rate_limits.py with every other
plan limit. The live runs of a user are one Redis hash, run id to the time the run
must have ended by, so a crashed process frees its slots on its own.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
import math
import time
import uuid

from prometheus_client import Counter

from app.api.v1.middleware.tiered_rate_limiter import RateLimitExceededException, tiered_limiter
from app.config.rate_limits import connector_concurrent_runners
from app.config.settings import settings
from app.constants.connectors import (
    CONNECTOR_CONCURRENT_RUNNERS_FEATURE,
    CONNECTOR_INSTALL_TIMEOUT_SECONDS,
    CONNECTOR_RUNNER_SECONDS_FEATURE,
    CONNECTOR_RUNNER_SLACK_SECONDS,
    CONNECTOR_RUNNING_KEY_PREFIX,
)
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.models.connector_models import ConnectorKind
from app.models.payment_models import PlanType
from app.services.connectors.runner import (
    ConnectorRunner,
    LoginSession,
    RunnerKind,
    RunRequest,
    RunResult,
)
from app.services.limit_upsell import capture_limit_hit
from app.services.payments.payment_service import payment_service
from app.utils.prometheus_registry import register_once
from shared.py.analytics import UserId
from shared.py.wide_events import log

_MS_PER_SECOND = 1000

CONNECTOR_RUNNER_SECONDS_TOTAL = register_once(
    "gaia_connector_runner_seconds_total",
    lambda: Counter(
        name="gaia_connector_runner_seconds_total",
        documentation="Seconds connector runners ran, install and cache restore included",
        labelnames=("runner", "kind"),
    ),
)


def create_connector_runner_series() -> None:
    """Create every runner-seconds series at zero, so its first increase is visible."""
    for runner in RunnerKind:
        for kind in ConnectorKind:
            CONNECTOR_RUNNER_SECONDS_TOTAL.labels(runner.value, kind.value)


class ConnectorLimitError(RuntimeError):
    """Raised when a plan's limit refuses a connector run before its runner starts."""


class ConnectorRuntimeSpentError(ConnectorLimitError):
    """Raised when the plan's runner time for the current window is already used up."""

    def __init__(self, reset_time: datetime | None) -> None:
        resets = f" It resets at {reset_time.isoformat()}." if reset_time else ""
        super().__init__(f"This plan's connector sandbox time is used up for now.{resets}")


class ConnectorBusyError(ConnectorLimitError):
    """Raised when a user already runs as many connector calls as their plan runs at once."""

    def __init__(self, limit: int) -> None:
        calls = "1 connector call" if limit == 1 else f"{limit} connector calls"
        super().__init__(
            f"{calls} already running, the most this plan runs at once. "
            "Wait for one to finish, then try again."
        )
        self.limit = limit


def _enforced() -> bool:
    return settings.deployment.enforces_usage_limits and not settings.DEV_UNLIMITED_RATE_LIMITS


@asynccontextmanager
async def runner_slot(user_id: str, plan: PlanType, lifetime_seconds: int) -> AsyncIterator[None]:
    """Hold one of the user's runner slots for a run that ends within lifetime_seconds.

    Raises ConnectorBusyError when the plan's slots are all held by runs still inside their own lifetime.
    """
    key = f"{CONNECTOR_RUNNING_KEY_PREFIX}:{user_id}"
    now = time.time()
    held = await redis_cache.client.hgetall(key)
    if ended := [slot for slot, ends_at in held.items() if float(ends_at) <= now]:
        await redis_cache.client.hdel(key, *ended)
    limit = connector_concurrent_runners(plan)
    # One named slot per allowed run, each claimed atomically; uncapped, a run names its own.
    slots = [str(index) for index in range(limit)] if _enforced() else [uuid.uuid4().hex]
    ends_at = str(now + lifetime_seconds)
    slot = await _claim(key, slots, ends_at)
    if slot is None:
        capture_limit_hit(UserId(user_id), CONNECTOR_CONCURRENT_RUNNERS_FEATURE, plan)
        log.warning(f"{LogTag.INTEGRATION} Connector run refused: too many at once", limit=limit)
        raise ConnectorBusyError(limit)
    await redis_cache.client.expire(key, lifetime_seconds)
    try:
        yield
    finally:
        await redis_cache.client.hdel(key, slot)


async def _claim(key: str, slots: list[str], ends_at: str) -> str | None:
    """Take the first free slot; None when another run holds every one."""
    for slot in slots:
        if await redis_cache.client.hsetnx(key, slot, ends_at):
            return slot
    return None


async def _charge(
    user_id: str, plan: PlanType, runner: RunnerKind, kind: ConnectorKind, seconds: int
) -> None:
    """Add a run's seconds to the runner-time counter and to the user's plan usage."""
    CONNECTOR_RUNNER_SECONDS_TOTAL.labels(runner.value, kind.value).inc(seconds)
    await tiered_limiter.record_usage(user_id, CONNECTOR_RUNNER_SECONDS_FEATURE, plan, seconds)
    log.set_ns("connector", runner=runner, runner_seconds=seconds)


async def _ensure_runner_time_left(user_id: str, plan: PlanType) -> None:
    """Refuse a run once the plan's runner-seconds window is spent; time is charged after each run."""
    try:
        await tiered_limiter.check_and_increment(
            user_id=user_id, feature_key=CONNECTOR_RUNNER_SECONDS_FEATURE, user_plan=plan, amount=0
        )
    except RateLimitExceededException as error:
        capture_limit_hit(UserId(user_id), CONNECTOR_RUNNER_SECONDS_FEATURE, plan)
        raise ConnectorRuntimeSpentError(error.reset_time) from error


def _lifetime(request: RunRequest) -> int:
    return (
        CONNECTOR_INSTALL_TIMEOUT_SECONDS + request.timeout_seconds + CONNECTOR_RUNNER_SLACK_SECONDS
    )


async def metered_run(
    user_id: str, runner: ConnectorRunner, kind: ConnectorKind, request: RunRequest
) -> RunResult:
    """Run one request in one of the user's runner slots, then charge them the seconds it took."""
    plan = await payment_service.get_cached_plan_type(user_id)
    await _ensure_runner_time_left(user_id, plan)
    async with runner_slot(user_id, plan, _lifetime(request)):
        result = await runner.run(request)
    await _charge(user_id, plan, runner.kind, kind, math.ceil(result.duration_ms / _MS_PER_SECOND))
    return result


@asynccontextmanager
async def metered_login(
    user_id: str, runner: ConnectorRunner, kind: ConnectorKind, request: RunRequest
) -> AsyncIterator[LoginSession]:
    """Hold one of the user's runner slots for a CLI login, then charge the seconds it ran.

    Raises ConnectorLimitError before the runner starts when the plan's slots or runner time are spent.
    """
    plan = await payment_service.get_cached_plan_type(user_id)
    await _ensure_runner_time_left(user_id, plan)
    async with runner_slot(user_id, plan, _lifetime(request)):
        started = time.monotonic()
        try:
            async with runner.login(request) as session:
                yield session
        finally:
            seconds = math.ceil(time.monotonic() - started)
            await _charge(user_id, plan, runner.kind, kind, seconds)
