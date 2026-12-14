"""Real-service fixtures for the repository contract suite.

The contract suite runs against real Postgres + real Redis, never mocks.

Isolation, so the default -n 4 xdist run is safe:
- Postgres: each worker has its own migrated database (tests/contracts/postgres/conftest.py).
- Redis: the app's redis_cache singleton is repointed at a per-worker Redis
  DB and flushed per test.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
import os
from pathlib import Path
import time

import pytest
from redis.asyncio import Redis

from shared.py.wide_events import _spawned_tasks
from tests.helpers import worker_redis_url
from tests.integration.real.db_fixtures import pg_engine, postgres_url
from tests.real_services import mark_real_services

# Imported to register the fixtures for this directory; `__all__` marks the re-export.
__all__ = ["pg_engine", "postgres_url"]


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    dir_root = Path(__file__).resolve().parent
    mark_real_services(item for item in items if item.path.is_relative_to(dir_root))


@pytest.fixture(scope="session")
def redis_url() -> str:
    return os.environ.get("REDIS_URL", "redis://localhost:6379/0")


@pytest.fixture(autouse=True)
async def redis(redis_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Redis]:
    """Real Redis repointed into redis_cache and flushed per test.

    Autouse so no contract test can accidentally hit the developer's default
    Redis DB and leak cache state into the next test.
    """
    from app.db.redis import redis_cache

    client: Redis = Redis.from_url(worker_redis_url(redis_url), decode_responses=True)
    await client.ping()
    monkeypatch.setattr(redis_cache, "redis", client)

    yield client

    await asyncio.gather(*_spawned_tasks, return_exceptions=True)
    await client.flushdb()
    await client.aclose()


@pytest.fixture
def local_time_offset_from_utc(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Move the process's local timezone off UTC for the test.

    The suite pins TZ=UTC, which makes a naive datetime.now() numerically
    identical to an aware UTC one — so a timestamp that forgot its timezone
    would look correct here and be hours wrong in production.
    """
    monkeypatch.setenv("TZ", "Asia/Kolkata")  # UTC+5:30
    time.tzset()
    try:
        yield
    finally:
        monkeypatch.undo()
        time.tzset()
