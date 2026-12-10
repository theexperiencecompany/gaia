"""Shared real-infra fixtures for the real-database suites.

Canonical home for the connection fixtures used by tests/integration/real/ and tests/e2e/test_hil_*_e2e.py. Import them into a conftest to register for a directory; they are plain functions so each suite controls its own scope/autouse policy.

The approach: patch the app's singletons to point at real test containers,
then call production functions directly. No rewriting production logic.

The repository layer reaches Postgres through one seam, app.db.postgresql.get_postgresql_engine;
pg_engine points it at a per-test engine on the migrated test database. Redis gets a real
connection patched into redis_cache the same way.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
import os

import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import NullPool

from app.config.oauth_config import OAUTH_INTEGRATIONS
import app.db.postgresql as postgresql_module
from app.db.repositories.integrations import integration_repository
from app.db.schema_migrations import upgrade_to_head
from tests.helpers import worker_redis_url

_migrated: set[str] = set()

# ---------------------------------------------------------------------------
# Session-scoped connections (one per test run)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def redis_url() -> str:
    return os.environ.get("REDIS_URL", "redis://localhost:6379/0")


@pytest.fixture(scope="session")
def postgres_url() -> str:
    # Always set: tests/offline_env.py defaults it before any test module loads.
    return os.environ["DATABASE_URL"]


# ---------------------------------------------------------------------------
# Per-test isolation: clean collections + patch app singletons
# ---------------------------------------------------------------------------


@pytest.fixture
async def pg_engine(
    postgres_url: str, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncEngine]:
    """Point the repository layer's Postgres seam (get_postgresql_engine) at a fresh per-test engine on the migrated test database.

    Rows are not emptied: tests that share the database delete what they seeded.
    """
    engine = postgresql_module.create_postgres_engine(postgres_url, poolclass=NullPool)

    async def engine_accessor() -> AsyncEngine:
        return engine

    monkeypatch.setattr(postgresql_module, "get_postgresql_engine", engine_accessor)
    if postgres_url not in _migrated:
        async with engine.begin() as connection:
            await connection.run_sync(upgrade_to_head)
        # What every pod registers at startup: the row each code-catalogue id's records reference.
        await integration_repository.register_platform(OAUTH_INTEGRATIONS)
        _migrated.add(postgres_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def real_redis(redis_url: str, monkeypatch):
    """Real Redis connection, patched into the app's redis_cache singleton so app code uses real Redis.

    Each xdist worker uses its own Redis DB so parallel tests don't wipe each other's keys during flushdb() teardown.
    """
    from app.db.redis import redis_cache

    client = Redis.from_url(worker_redis_url(redis_url), decode_responses=True)
    await client.ping()

    monkeypatch.setattr(redis_cache, "redis", client)

    yield client

    await client.flushdb()
    await client.aclose()
