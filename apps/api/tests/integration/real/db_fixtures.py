"""Shared real-infra fixtures for the real-database suites.

Canonical home for the connection fixtures used by tests/integration/real/ and tests/e2e/test_hil_*_e2e.py. Import them into a conftest to register for a directory; they are plain functions so each suite controls its own scope/autouse policy.

The approach: patch the app's singletons to point at real test containers,
then call production functions directly. No rewriting production logic.

The repository layer reaches Postgres through one seam, app.db.postgresql.get_postgresql_engine;
pg_engine points it at a per-test engine on this xdist worker's own migrated database, the way
each worker has its own Redis DB. Redis gets a real connection patched into redis_cache the same way.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
import os

import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config.oauth_config import OAUTH_INTEGRATIONS
from app.config.settings import settings
import app.db.postgresql as postgresql_module
from app.db.redis import redis_cache
from app.db.repositories.integrations import integration_repository
from app.db.repositories.users import user_repository
from app.models.user_models import UserDocument
from shared.py.ids import new_object_id
from tests.connector_factories import make_connector_doc, make_connector_spec
from tests.helpers import (
    create_test_engine,
    ensure_migrated_database,
    worker_database_url,
    worker_redis_url,
)

# ---------------------------------------------------------------------------
# Session-scoped connections (one per test run)
# ---------------------------------------------------------------------------


def _redis_url() -> str:
    return os.environ.get("REDIS_URL", "redis://localhost:6379/0")


@pytest.fixture(scope="session")
def redis_url() -> str:
    return _redis_url()


@pytest.fixture(scope="session")
def postgres_url() -> str:
    """Return this worker's migrated database: a users row cascades, so a worker deleting the shared test user's wiped another's data."""
    url = worker_database_url("real")
    asyncio.run(ensure_migrated_database(url))
    asyncio.run(_register_platform(url, _redis_url()))
    return url


async def _register_platform(postgres_url: str, redis_url: str) -> None:
    """Register the rows each code-catalogue id references, as every pod does at startup, on a loop and Redis client of its own.

    Run from a test's fixture instead, its cache writes pooled a connection on that test's loop into
    whatever client a module had patched into redis_cache, and the module's tests then read it (#2442).
    """
    engine = create_test_engine(postgres_url)
    client = Redis.from_url(worker_redis_url(redis_url), decode_responses=True)

    async def engine_accessor() -> AsyncEngine:
        return engine

    try:
        with pytest.MonkeyPatch.context() as patches:
            patches.setattr(postgresql_module, "get_postgresql_engine", engine_accessor)
            patches.setattr(redis_cache, "redis", client)
            await integration_repository.register_platform(OAUTH_INTEGRATIONS)
    finally:
        await client.aclose()
        await engine.dispose()


# ---------------------------------------------------------------------------
# Per-test isolation: clean collections + patch app singletons
# ---------------------------------------------------------------------------


@pytest.fixture
async def pg_engine(
    postgres_url: str, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncEngine]:
    """Point the repository layer's Postgres seam (get_postgresql_engine) at a fresh per-test engine on this worker's migrated database.

    settings.POSTGRES_URL follows, so an engine the app builds itself (a live app's provider) dials
    the same database. Rows are not emptied: tests on one worker delete what they seeded.
    """
    engine = create_test_engine(postgres_url)

    async def engine_accessor() -> AsyncEngine:
        return engine

    monkeypatch.setattr(postgresql_module, "get_postgresql_engine", engine_accessor)
    monkeypatch.setattr(settings, "POSTGRES_URL", postgres_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def real_redis(redis_url: str, monkeypatch):
    """Real Redis connection, patched into the app's redis_cache singleton so app code uses real Redis.

    Each xdist worker uses its own Redis DB so parallel tests don't wipe each other's keys during flushdb() teardown.
    """
    client = Redis.from_url(worker_redis_url(redis_url), decode_responses=True)
    await client.ping()

    monkeypatch.setattr(redis_cache, "redis", client)

    yield client

    await client.flushdb()
    await client.aclose()


@pytest.fixture
async def make_user(real_redis: Redis) -> AsyncIterator[Callable[[], Awaitable[str]]]:
    """Create real users rows through the repository, as every signed-in request's activity write demands, and delete them after."""
    seeded: list[str] = []

    async def _make() -> str:
        # A fresh signup, so the user is active and their tracked todos run.
        user = await user_repository.create(
            UserDocument(
                email=f"{new_object_id()}@gaia.local",
                name="Real Infra",
                timezone="UTC",
                created_at=datetime.now(UTC),
            )
        )
        seeded.append(user.id)
        return user.id

    yield _make

    for user in seeded:
        await user_repository.delete(user)


@pytest.fixture
async def make_connector_row() -> AsyncIterator[Callable[[str, str], Awaitable[None]]]:
    """Store a connector's integration row under an id, as a credential's foreign key demands, and delete it after."""
    seeded: list[tuple[str, str]] = []

    async def _make(owner_id: str, integration_id: str) -> None:
        await integration_repository.create(
            make_connector_doc(
                integration_id,
                owner_id,
                make_connector_spec(provider_domain=f"{integration_id}.example"),
            )
        )
        seeded.append((integration_id, owner_id))

    yield _make

    for integration_id, owner_id in seeded:
        await integration_repository.delete_custom(integration_id, owner_id)
