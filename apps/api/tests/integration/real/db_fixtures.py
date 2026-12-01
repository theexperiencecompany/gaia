"""Shared real-infra fixtures for the real-database suites.

Canonical home for the connection fixtures used by tests/integration/real/ and tests/e2e/test_hil_*_e2e.py. Import them into a conftest to register for a directory; they are plain functions so each suite controls its own scope/autouse policy.

The approach: patch the app's singletons to point at real test containers,
then call production functions directly. No rewriting production logic.

Root conftest.py globally patches _get_mongodb_instance to MagicMock. We
work around that through one seam: app.db.repositories.base.get_async_collection,
which every repository resolves on each call — patching it (see mongo_db)
points the whole repository layer at a real per-test Motor client. Redis gets a
real connection patched into redis_cache the same way.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC
import os
import uuid

from motor.motor_asyncio import AsyncIOMotorClient
import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.config.settings import settings
import app.db.postgresql as postgresql_module
from tests.helpers import worker_mongo_db_name, worker_redis_url

_schema_ready = False

# ---------------------------------------------------------------------------
# Session-scoped connections (one per test run)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def mongodb_url() -> str:
    # The URL the app itself connects with, so service tests hit the same Mongo
    # (mirrors tests/contracts/conftest.py). Falls back to a no-auth localhost
    # dev Mongo; CI exports MONGO_DB with its containerized credentials.
    return os.environ.get("MONGO_DB", "mongodb://localhost:27017/gaia_test")


@pytest.fixture(scope="session")
def redis_url() -> str:
    return os.environ.get("REDIS_URL", "redis://localhost:6379/0")


@pytest.fixture(scope="session")
def postgres_url() -> str:
    # Always set: tests/offline_env.py defaults it before any test module loads.
    return os.environ["DATABASE_URL"]


@pytest.fixture
async def pg_engine(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[AsyncEngine, None]:
    """Per-test Postgres engine patched into the production session accessor."""
    global _schema_ready
    assert settings.POSTGRES_URL, "POSTGRES_URL must be configured for real Postgres tests"
    url, connect_args = postgresql_module._adapt_url_for_asyncpg(settings.POSTGRES_URL)
    engine = create_async_engine(url, poolclass=NullPool, connect_args=connect_args)

    if not _schema_ready:
        async with engine.begin() as conn:
            await postgresql_module.bootstrap_schema(conn)
        _schema_ready = True

    async def _get_engine() -> AsyncEngine:
        # Must be async: replaces get_postgresql_engine which is awaited by callers.
        await asyncio.sleep(0)
        return engine

    monkeypatch.setattr(postgresql_module, "get_postgresql_engine", _get_engine)
    yield engine
    await engine.dispose()


@pytest.fixture
async def isolated_pg_engine(
    pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[AsyncEngine, None]:
    """Yield a Postgres engine on a schema of the test's own, for a test that reads or rewrites a whole table.

    The shared database keeps rows from every other run and worker; this schema holds only what the
    test writes, and is dropped after it.
    """
    schema = f"t_{uuid.uuid4().hex}"
    async with pg_engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    url, connect_args = postgresql_module._adapt_url_for_asyncpg(settings.POSTGRES_URL or "")
    engine = create_async_engine(
        url,
        poolclass=NullPool,
        connect_args={**connect_args, "server_settings": {"search_path": schema}},
    )
    async with engine.begin() as conn:
        await postgresql_module.bootstrap_schema(conn)

    async def _get_engine() -> AsyncEngine:
        await asyncio.sleep(0)
        return engine

    monkeypatch.setattr(postgresql_module, "get_postgresql_engine", _get_engine)
    yield engine
    await engine.dispose()
    async with pg_engine.begin() as conn:
        await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


# ---------------------------------------------------------------------------
# Per-test isolation: clean collections + patch app singletons
# ---------------------------------------------------------------------------


@pytest.fixture
async def mongo_db(mongodb_url: str, monkeypatch):
    """Return a real MongoDB handle, with the repository layer pointed at it via get_async_collection (same seam as tests/contracts/conftest.py).

    Creates a fresh per-test Motor client, since a session-scoped client can't be reused across function-scoped async fixtures on a "function"-scoped event loop; the database is per-xdist-worker (worker_mongo_db_name) so parallel workers don't collide.
    """
    # Server selection pinned to 5s (as tests/contracts/conftest.py) so the root conftest's
    # 100ms MONGO_DB default cannot flake a real connection; tz-aware as the app's own client.
    client: AsyncIOMotorClient = AsyncIOMotorClient(
        mongodb_url, tz_aware=True, tzinfo=UTC, serverSelectionTimeoutMS=5000
    )
    db = client[worker_mongo_db_name()]

    monkeypatch.setattr("app.db.repositories.base.get_async_collection", lambda name: db[name])

    yield db

    client.close()


@pytest.fixture
async def hil_approvals_collection(mongo_db):
    """Real hil_approvals collection, emptied around each test.

    Not autouse here — suites that stream chat on every turn (see the
    tests/integration/real conftest) re-register it autouse so approval
    records can be asserted on exactly; suites that only read it once opt in
    explicitly (see tests/e2e/conftest.py).
    """
    coll = mongo_db["hil_approvals"]
    await coll.delete_many({})

    yield coll

    await coll.delete_many({})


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
