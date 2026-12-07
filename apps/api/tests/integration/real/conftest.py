"""
Fixtures for service integration tests with real databases.

The approach: patch the app's singletons to point at real test containers,
then call production functions directly. No rewriting production logic.

Root conftest.py globally patches _get_mongodb_instance to MagicMock. We work
around that through one seam: app.db.repositories.base.get_async_collection,
which every repository resolves on each call — patching it (see mongo_db)
points the whole repository layer at a real per-test Motor client. Redis gets a
real connection patched into redis_cache the same way.

The shared DB connection fixtures (mongodb_url, redis_url,
postgres_url, mongo_db, real_redis, hil_approvals_collection)
live in tests/integration/real/db_fixtures.py — the e2e suite's
real-infra tests (tests/e2e/test_hil_*_e2e.py) import the same fixtures.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

from arq.connections import ArqRedis
from bson import ObjectId
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
import uvicorn

from app.agents.core.graph_builder.checkpointer_manager import CheckpointerManager
from app.api.v1.middleware.auth import PostHogRequestContextMiddleware
from app.constants.cache import (
    REPO_GLOBAL_SCOPE,
    SUBSCRIPTION_PLAN_CACHE_PREFIX,
    SUBSCRIPTION_PLAN_CACHE_TTL,
)
from app.constants.chat import CONVERSATION_ENTRIES_COLLECTION
from app.db.mongodb.indexes import (
    CONVERSATION_ENTRY_INDEXES,
    CONVERSATION_SWEEP_KEYS,
    CONVERSATION_SWEEP_OPTIONS,
    TODO_OPEN_EXTERNAL_REF_KEYS,
    TODO_OPEN_EXTERNAL_REF_OPTIONS,
)
from app.db.redis import delete_cache, redis_cache
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.users import user_repository
from app.models.conversation_models import ConversationDocument
from app.models.payment_models import PlanType
from app.services.conversation.mongo_log import MongoConversationLog
from app.services.conversation.ports import RuntimePorts
from app.services.conversation.runtime import install_runtime_ports
from app.utils.artifact_utils import FILE_LINKS
from app.utils.redis_utils import RedisPoolManager
from shared.py.wide_events import _spawned_tasks
from tests.helpers import (
    HeaderDrivenAuthMiddleware,
    log_history,
    pg_advisory_lock,
    pick_free_port,
    worker_redis_url,
)
from tests.integration.real.db_fixtures import (
    hil_approvals_collection,
    mongo_db,
    mongodb_url,
    pg_engine,
    postgres_url,
    real_redis,
    redis_url,
)
from tests.integration.real.ledger_fixtures import edges
from tests.real_services import mark_real_services
from tests.unit.services.conversation.runtime_doubles import (
    RecordingAnalytics,
    RecordingEffects,
    RecordingFrames,
    ScriptedApprovals,
    ScriptedRunner,
    TickGate,
)

__all__ = [
    "edges",
    "hil_approvals_collection",
    "mongo_db",
    "mongodb_url",
    "pg_engine",
    "postgres_url",
    "real_redis",
    "redis_url",
]


@pytest.fixture(autouse=True)
async def _autouse_hil_approvals_collection(hil_approvals_collection) -> None:
    """Every real-infra test gets a clean approvals collection.

    The chat stream reads it on *every* turn — it checks whether the user's
    message answers a pending approval before running the agent — so any test
    that streams a message touches it. The shared fixture stays opt-in in
    db_fixtures.py; this suite applies it to all tests.
    """


# ---------------------------------------------------------------------------
# Per-test isolation: clean collections + patch app singletons
# ---------------------------------------------------------------------------


@pytest.fixture
async def arq_pool(redis_url: str, real_redis: Redis) -> AsyncIterator[ArqRedis]:
    """Give each test's loop its own ARQ pool: linking a chat platform queues the day-zero hello."""
    pool = ArqRedis.from_url(worker_redis_url(redis_url))
    with patch.object(RedisPoolManager, "get_pool", AsyncMock(return_value=pool)):
        yield pool
    await pool.aclose()


async def _no_tick() -> None:
    return None


@pytest.fixture
def conversation_runtime(
    conversations_collection: object, real_redis: Redis
) -> Iterator[MongoConversationLog]:
    """Install the conversation runtime on the real Mongo log, its runner and effects recorded."""
    log = MongoConversationLog(conversation_log_repository, lambda: datetime.now(UTC))
    install_runtime_ports(
        RuntimePorts(
            log=log,
            runner=ScriptedRunner(TickGate()),
            frames=RecordingFrames(),
            effects=RecordingEffects(),
            approvals=ScriptedApprovals(),
            analytics=RecordingAnalytics(),
            clock=lambda: datetime.now(UTC),
            tick=_no_tick,
            links=FILE_LINKS,
        )
    )
    with patch("app.services.conversation_service.capture"):
        yield log


@pytest.fixture
async def conversations_collection(mongo_db):
    """Return the real conversations collection production code reads, emptied around each test with its entries."""
    coll = mongo_db["conversations"]
    entries = mongo_db[CONVERSATION_ENTRIES_COLLECTION]
    for keys, options in CONVERSATION_ENTRY_INDEXES:
        await entries.create_index(keys, **options)
    await coll.create_index(CONVERSATION_SWEEP_KEYS, **CONVERSATION_SWEEP_OPTIONS)
    await coll.delete_many({})
    await entries.delete_many({})

    yield coll

    await asyncio.gather(*_spawned_tasks, return_exceptions=True)
    await coll.delete_many({})
    await entries.delete_many({})


@asynccontextmanager
async def _device_bridge_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run only the device-bridge listener startup, skipping the rest of unified_startup.

    Needs start_up_listener/start_revoke_listener for real (cross-pod Redis routing) without the eager stack (LLM providers, pgvector, RabbitMQ, reminders) unified_startup also brings up. Shutdown disposes and resets only postgresql_engine — a full unified_shutdown would tear down the process-wide scheduler/consumer singletons shared with unrelated tests, and dispose alone would leave the next test's aget() a closed engine bound to this test's dead event loop.
    """
    # Function-local so importing this conftest never drags the app's device-bridge
    # stack into every service test run — only the tests that build the live app.
    from app.core.lazy_loader import providers
    from app.core.provider_registration import register_lazy_providers
    from app.db.postgresql import close_postgresql_db
    from app.services.device.revoke_listener import start_revoke_listener, stop_revoke_listener
    from app.services.device.up_listener import start_up_listener, stop_up_listener

    register_lazy_providers()
    start_revoke_listener()
    start_up_listener()
    try:
        yield
    finally:
        await stop_up_listener()
        await stop_revoke_listener()
        await close_postgresql_db()
        # This teardown runs inside the app's own loop, where the sync reset()
        # refuses to run — it cannot take the async lock and could be undone by
        # an in-flight initialization.
        await providers.areset("postgresql_engine")


def _live_middleware(app: FastAPI) -> None:
    """CORS plus the analytics context every captured route runs inside, as in production."""
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(PostHogRequestContextMiddleware)


def _create_live_app() -> FastAPI:
    """Build the real GAIA FastAPI app, swapping only the startup stack (see _device_bridge_lifespan) and WorkOS SSO (see HeaderDrivenAuthMiddleware); every other route, dependency, and service function is the real production code."""
    with (
        patch("app.core.app_factory.lifespan", _device_bridge_lifespan),
        patch("app.core.app_factory.configure_middleware", _live_middleware),
    ):
        # Function-local so importing this conftest never builds the app factory's
        # import graph for service tests that never spin up a live server.
        from app.core.app_factory import create_app

        app = create_app()
    app.add_middleware(HeaderDrivenAuthMiddleware)
    return app


class LiveApiServer:
    """A real uvicorn server bound to a real localhost port, running the GAIA app in-process so the real gaia bridge daemon can dial into it over an actual WebSocket."""

    def __init__(self, port: int, app: FastAPI) -> None:
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        self._server = uvicorn.Server(config)
        self._server.config.load()
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._server.serve())
        for _ in range(100):
            if self._server.started:
                return
            await asyncio.sleep(0.05)
        raise RuntimeError("Live GAIA API server did not start in 5s")

    async def stop(self) -> None:
        self._server.should_exit = True
        if self._task is not None:
            await self._task


@pytest.fixture
async def live_api_server(
    real_redis: Redis, mongo_db, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[LiveApiServer]:
    """Start a live, real GAIA API bound to a real localhost port.

    Depends on real_redis and mongo_db so redis_cache.redis and the repository layer's Motor client are rebound to this test's event loop before the app starts — otherwise the device register path hits an earlier test's closed loop and raises RuntimeError: Event loop is closed.
    """
    from app.services.device import device_service

    # PAIRING_POLL_INTERVAL_SECONDS is normally 5s; sped up to 1s here, the wire contract itself still runs for real.
    monkeypatch.setattr(device_service, "PAIRING_POLL_INTERVAL_SECONDS", 1)
    app = _create_live_app()
    server = LiveApiServer(pick_free_port(), app)
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


# Held for a whole bridge-table test: the teardown TRUNCATE is table-wide, and on
# another xdist worker it deleted a device between a test's seed and its insert.
BRIDGE_TABLES_LOCK_ID = 743_001_995


@pytest.fixture
async def clean_bridge_tables(
    live_api_server: LiveApiServer, postgres_url: str
) -> AsyncIterator[None]:
    """Run the test alone on the device-bridge tables, then truncate them.

    Without this, rows a previous run committed for the same test-user id accumulate across runs and corrupt assert-exact-count tests. Runs in teardown only, before live_api_server disposes the engine (teardown order is the reverse of setup order).
    """
    from app.core.lazy_loader import providers

    async with pg_advisory_lock(postgres_url, BRIDGE_TABLES_LOCK_ID):
        yield

        engine = await providers.aget("postgresql_engine")
        if engine is None:
            return
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    text("TRUNCATE bridge_device_mcp_servers, bridge_devices CASCADE")
                )
        except ProgrammingError:
            # First-ever run against a fresh DB where no device-bridge test has
            # created the tables yet — nothing to clean up.
            pass


@pytest.fixture
def make_conversation(conversations_collection):
    """Seed a conversation in real MongoDB through the repository: its head, then any messages as entries.

    A datetime passed for createdAt is normalized to the ISO string production stores.
    """

    async def _make(user_id: str, conv_id: str | None = None, **overrides):
        conv_id = conv_id or f"conv_{ObjectId()}"
        messages = overrides.pop("messages", [])
        created_at = overrides.pop("createdAt", datetime.now(UTC))
        if isinstance(created_at, datetime):
            created_at = created_at.isoformat()
        doc = {
            "user_id": user_id,
            "conversation_id": conv_id,
            "description": "Test conversation",
            "source": "web",
            "createdAt": created_at,
            "updatedAt": datetime.now(UTC),
            **overrides,
        }
        await conversation_repository.create(ConversationDocument.model_validate(doc))
        await log_history(conv_id, user_id, messages)
        return conv_id

    return _make


@pytest.fixture
async def make_pro_subscription(mongo_db, real_redis: Redis):
    """Make a user PRO for the paid-only gate, in real storage.

    Writes both halves of PRO state: the subscriptions row (what production reads) and the Redis plan-cache entry get_cached_plan_type checks first — required because the root conftest.py patches payment_service.get_user_subscription_status to a FREE stub session-wide, which is what a cache miss falls through to. Both are removed afterward so a later test can't inherit a stale PRO.
    """
    seeded: list[tuple[str, object]] = []

    async def _make(user_id: str) -> None:
        now = datetime.now(UTC)
        result = await mongo_db["subscriptions"].insert_one(
            {
                "dodo_subscription_id": f"sub_test_{ObjectId()}",
                "user_id": user_id,
                "status": "active",
                "created_at": now,
                "updated_at": now,
            }
        )
        seeded.append((user_id, result.inserted_id))
        await redis_cache.set(
            f"{SUBSCRIPTION_PLAN_CACHE_PREFIX}{user_id}",
            {"plan_type": PlanType.PRO.value},
            ttl=SUBSCRIPTION_PLAN_CACHE_TTL,
        )

    yield _make

    for user_id, inserted_id in seeded:
        await mongo_db["subscriptions"].delete_one({"_id": inserted_id})
        await real_redis.delete(f"{SUBSCRIPTION_PLAN_CACHE_PREFIX}{user_id}")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Put this directory behind the real-services gate.

    pytest calls this hook with EVERY collected item, so scope the mark to this
    conftest's own directory.
    """

    dir_root = Path(__file__).resolve().parent
    mark_real_services(item for item in items if item.path.is_relative_to(dir_root))


@pytest.fixture
async def make_user(mongo_db) -> AsyncIterator[Callable[[], Awaitable[str]]]:
    """Seed real users rows, as every signed-in request's activity write demands, and remove them after."""
    seeded: list[ObjectId] = []

    async def _make() -> str:
        user = ObjectId()
        await mongo_db["users"].insert_one(
            {
                "_id": user,
                "email": f"{user}@gaia.local",
                "name": "Real Infra",
                "timezone": "UTC",
                # A fresh signup, so the user is active and their tracked todos run.
                "created_at": datetime.now(UTC),
            }
        )
        seeded.append(user)
        return str(user)

    yield _make

    await mongo_db["users"].delete_many({"_id": {"$in": seeded}})
    for user in seeded:
        await delete_cache(user_repository.cache_policy.entity_key(REPO_GLOBAL_SCOPE, str(user)))


@pytest.fixture
async def user_id(mongo_db, real_redis: Redis, make_user) -> AsyncIterator[str]:
    """Seed a todo owner as a real users row, as require_owner demands, and remove its rows after."""
    await mongo_db["todos"].create_index(
        TODO_OPEN_EXTERNAL_REF_KEYS, **TODO_OPEN_EXTERNAL_REF_OPTIONS
    )
    owner = await make_user()
    yield owner
    await mongo_db["todos"].delete_many({"user_id": owner})
    await mongo_db["projects"].delete_many({"user_id": owner})


@pytest.fixture
async def manager(postgres_url: str) -> AsyncIterator[CheckpointerManager]:
    """Yield a real Postgres checkpointer for a comms graph built in the test."""
    mgr = CheckpointerManager(conninfo=postgres_url)
    await mgr.setup()
    yield mgr
    await mgr.close()
