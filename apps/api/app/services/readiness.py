"""Readiness: whether every backing service answers a real request.

Liveness (/health) says the API process is up; this says it can do work. Each
check is a genuine round-trip through the client the app itself uses, bounded
by a timeout so one hung dependency cannot stall the probe.
"""

import asyncio
from collections.abc import Awaitable, Callable
import time

from sqlalchemy import text

from app.constants.log_tags import LogTag
from app.db.postgresql import get_postgresql_engine
from app.db.rabbitmq import get_rabbitmq_publisher
from app.db.redis import redis_cache
from app.models.health_models import DependencyStatus, ReadinessResponse
from shared.py.wide_events import log

READINESS_CHECK_TIMEOUT_SECONDS = 2.0


# Pings cut off at the timeout, held until their cancellation finishes so none is garbage-collected mid-flight.
_cancelling_pings: set[asyncio.Task[None]] = set()


class DependencyNotConnectedError(ConnectionError):
    """A client reported itself disconnected without raising."""


async def _ping_postgres() -> None:
    engine = await get_postgresql_engine()
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def _ping_redis() -> None:
    await redis_cache.client.ping()


async def _ping_rabbitmq() -> None:
    publisher = await get_rabbitmq_publisher()
    if not await publisher.is_connected():
        raise DependencyNotConnectedError("RabbitMQ connection is closed")


DEPENDENCY_CHECKS: dict[str, Callable[[], Awaitable[None]]] = {
    "postgres": _ping_postgres,
    "redis": _ping_redis,
    "rabbitmq": _ping_rabbitmq,
}


async def _bounded(ping: Callable[[], Awaitable[None]]) -> None:
    """Run a ping for at most the timeout without waiting on its cancellation.

    wait_for blocks on the cancelled ping's cleanup, and asyncpg's cleanup against a paused PostgreSQL
    waits on the server, so the probe would hang long past its bound.
    """
    task = asyncio.ensure_future(ping())
    done, _ = await asyncio.wait({task}, timeout=READINESS_CHECK_TIMEOUT_SECONDS)
    if done:
        return task.result()
    _cancelling_pings.add(task)
    task.add_done_callback(_cancelling_pings.discard)
    task.add_done_callback(lambda finished: finished.cancelled() or finished.exception())
    task.cancel()
    raise TimeoutError


async def _check(name: str, ping: Callable[[], Awaitable[None]]) -> DependencyStatus:
    started = time.monotonic()
    try:
        await _bounded(ping)
    except Exception as e:  # each failure is reported for its dependency, never swallowed
        log.warning(
            f"{LogTag.STARTUP} Readiness check failed",
            dependency=name,
            error=str(e),
            error_type=type(e).__name__,
        )
        return DependencyStatus(
            name=name,
            ok=False,
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            error_type=type(e).__name__,
        )
    return DependencyStatus(
        name=name, ok=True, latency_ms=round((time.monotonic() - started) * 1000, 2)
    )


async def check_readiness() -> ReadinessResponse:
    """Run every dependency check concurrently and report each outcome."""
    results = await asyncio.gather(
        *(_check(name, ping) for name, ping in DEPENDENCY_CHECKS.items())
    )
    ready = all(result.ok for result in results)
    return ReadinessResponse(status="ready" if ready else "not_ready", dependencies=list(results))
