"""Shared real-infra fixtures for the real-database suites.

Canonical home for the store fixtures of tests/integration/, tests/e2e/ and tests/contracts/. Import them into a conftest to register for a directory; they are plain functions so each suite controls its own scope/autouse policy.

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
import math
from typing import cast

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
import pytest
from redis.asyncio import Redis
from redis.asyncio.lock import Lock
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agents.core.graph_builder.checkpointer_manager import CheckpointerManager
from app.config.oauth_config import OAUTH_INTEGRATIONS
from app.config.settings import settings
import app.db.postgresql as postgresql_module
from app.db.redis import redis_cache
from app.db.repositories.integrations import integration_repository
from app.db.repositories.users import user_repository
from app.models.user_models import UserDocument
from shared.py.ids import new_object_id
from tests._harness.waits import until
from tests._harness.worker_redis import WorkerRedis, worker_redis
from tests.connector_factories import make_connector_doc, make_connector_spec
from tests.helpers import (
    create_test_engine,
    ensure_migrated_database,
    worker_database_url,
    worker_redis_url,
)
from tests.real_services import real_services_opted_in

# ---------------------------------------------------------------------------
# Session-scoped connections (one per test run)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def redis_url() -> str:
    """Return this worker's own Redis database."""
    return worker_redis_url()


@pytest.fixture(scope="session")
def postgres_url() -> str:
    """Return this worker's migrated database: a users row cascades, so a worker deleting the shared test user's wiped another's data."""
    url = worker_database_url("real")
    asyncio.run(ensure_migrated_database(url))
    asyncio.run(_register_platform(url))
    return url


async def _register_platform(postgres_url: str) -> None:
    """Register the rows each code-catalogue id references, as every pod does at startup, on a loop and Redis client of its own.

    Run from a test's fixture instead, its cache writes pooled a connection on that test's loop into
    whatever client a module had patched into redis_cache, and the module's tests then read it (#2442).
    """
    engine = create_test_engine(postgres_url)
    client = worker_redis()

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
async def real_redis(redis_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[WorkerRedis]:
    """Patch a client on this worker's Redis into the app's redis_cache singleton, and empty it after the test."""
    client = worker_redis(redis_url)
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


@pytest.fixture
def lock_refused(monkeypatch: pytest.MonkeyPatch) -> asyncio.Event:
    """Return an event set once someone asked Redis for a lock another holds, so an overlap is real."""
    refused = asyncio.Event()
    ask = Lock.do_acquire

    async def asked(self: Lock, token: str) -> bool:
        if await ask(self, token):
            return True
        refused.set()
        return False

    monkeypatch.setattr(Lock, "do_acquire", asked)
    return refused


class LeaseRenewals:
    """Counts what a lock's watchdog renewed, so a test sees a lease outlive its own length."""

    def __init__(self) -> None:
        self.renewed = 0

    async def outlive(self, *, leases: int, lease_seconds: float, renew_seconds: float) -> None:
        """Return once renewals alone have carried the lease past this many of its lengths."""
        enough = self.renewed + math.ceil(leases * lease_seconds / renew_seconds)
        await until(
            lambda: self.renewed >= enough,
            f"the lease renewed {enough} times",
            within=60,
            seen=lambda: f"{self.renewed} renewals",
        )


@pytest.fixture
def lease_renewals(monkeypatch: pytest.MonkeyPatch) -> LeaseRenewals:
    renewals = LeaseRenewals()
    extend = Lock.extend

    async def extended(self: Lock, additional_time: float, replace_ttl: bool = False) -> bool:
        renewed = await extend(self, additional_time, replace_ttl)
        renewals.renewed += 1
        return renewed

    monkeypatch.setattr(Lock, "extend", extended)
    return renewals


@pytest.fixture
async def checkpointer_manager(postgres_url: str) -> AsyncIterator[CheckpointerManager]:
    """Yield the app's own checkpointer manager on this worker's migrated database."""
    manager = CheckpointerManager(conninfo=postgres_url, max_pool_size=5)
    try:
        yield await manager.setup()
    finally:
        await manager.close()


@pytest.fixture
def pg_checkpointer(checkpointer_manager: CheckpointerManager) -> AsyncPostgresSaver:
    return checkpointer_manager.get_checkpointer()


@pytest.fixture
def memory_saver(request: pytest.FixtureRequest) -> BaseCheckpointSaver[str]:
    """Return LangGraph's checkpointer: Postgres when real services are up, else in memory."""
    if not real_services_opted_in():
        return MemorySaver()
    return cast(AsyncPostgresSaver, request.getfixturevalue("pg_checkpointer"))
