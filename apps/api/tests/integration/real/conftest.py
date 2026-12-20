"""
Fixtures for service integration tests with real databases.

The approach: patch the app's singletons to point at real test containers,
then call production functions directly. No rewriting production logic.

The repository layer reaches Postgres through one seam, get_postgresql_engine, which
pg_engine points at a per-test engine. Redis gets a real connection patched into
redis_cache the same way.

The shared DB connection fixtures (redis_url, postgres_url, pg_engine, real_redis)
live in tests/integration/real/db_fixtures.py — the e2e suite's
real-infra tests (tests/e2e/test_hil_*_e2e.py) import the same fixtures.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from arq.connections import ArqRedis
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import psycopg
import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine
import uvicorn

from app.agents.core.graph_builder.checkpointer_manager import CheckpointerManager
from app.api.v1.middleware.auth import PostHogRequestContextMiddleware
from app.constants.cache import (
    SUBSCRIPTION_PLAN_CACHE_PREFIX,
    SUBSCRIPTION_PLAN_CACHE_TTL,
)
from app.db.redis import redis_cache
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.models.conversation_models import ConversationDocument
from app.models.payment_models import PlanType, SubscriptionDocument, SubscriptionStatus
from app.models.user_models import UserDocument
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.ports import RuntimePorts
from app.services.conversation.runtime import install_runtime_ports
from app.utils.artifact_utils import FILE_LINKS
from app.utils.redis_utils import RedisPoolManager
from shared.py.ids import new_object_id
from shared.py.wide_events import _spawned_tasks
from tests.conftest import FAKE_USER
from tests.helpers import (
    HeaderDrivenAuthMiddleware,
    drop_postgres_user,
    ensure_postgres_user,
    log_history,
    pick_free_port,
    worker_redis_url,
)
from tests.integration.real.db_fixtures import (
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
    "pg_engine",
    "postgres_url",
    "real_redis",
    "redis_url",
]


@pytest.fixture(autouse=True)
async def _autouse_pg_engine(pg_engine: AsyncEngine) -> None:
    """Every real-infra test reaches Postgres through the repository seam, whether or not it seeds a row.

    The ported repositories (users, bot sessions, billing) read it on any path that touches them, and
    this conftest has no lifespan that registers the app's own engine provider.
    """


# ---------------------------------------------------------------------------
# Per-test isolation: clean collections + patch app singletons
# ---------------------------------------------------------------------------


async def _no_tick() -> None:
    return None


@pytest.fixture
def conversation_runtime(
    conversation_owners: ConversationOwners, real_redis: Redis
) -> Iterator[ConversationLogStore]:
    """Install the conversation runtime on the real Postgres log, its runner and effects recorded."""
    log = ConversationLogStore(conversation_log_repository, lambda: datetime.now(UTC))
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
async def arq_pool(redis_url: str, real_redis: Redis) -> AsyncIterator[ArqRedis]:
    """Give each test's loop its own ARQ pool: linking a chat platform queues the day-zero hello."""
    pool = ArqRedis.from_url(worker_redis_url(redis_url))
    with patch.object(RedisPoolManager, "get_pool", AsyncMock(return_value=pool)):
        yield pool
    await pool.aclose()


class ConversationOwners:
    """The users whose conversations a test seeds: each gets its users row, and leaves with everything it owns."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        self._owners: set[str] = set()
        self._inserted: list[str] = []

    async def own(self, user_id: str) -> str:
        """Make sure user_id has the users row its conversations' foreign key needs; return it."""
        if user_id in self._owners:
            return user_id
        self._owners.add(user_id)
        if await ensure_postgres_user(self.engine, user_id):
            self._inserted.append(user_id)
        return user_id

    async def drop(self) -> None:
        """Delete every owner's conversations, and the users rows this test inserted, with all they own."""
        async with self.engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM conversations WHERE user_id = ANY(:owners)"),
                {"owners": sorted(self._owners)},
            )
        for user_id in self._inserted:
            await drop_postgres_user(self.engine, user_id)


@pytest.fixture
async def conversation_owners(pg_engine: AsyncEngine) -> AsyncIterator[ConversationOwners]:
    """Return the owners of the Postgres conversations a test seeds, starting with the test identity.

    Every live request authenticates as FAKE_USER, so its users row is there before any route
    creates a conversation; each owner's conversations, entries and approvals go after the test.
    """
    owners = ConversationOwners(pg_engine)
    await owners.own(FAKE_USER.user_id)

    yield owners

    await asyncio.gather(*_spawned_tasks, return_exceptions=True)
    await owners.drop()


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
    real_redis: Redis, pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[LiveApiServer]:
    """Start a live, real GAIA API bound to a real localhost port.

    Depends on real_redis and pg_engine so redis_cache.redis and the repository layer's engine are rebound to this test's event loop before the app starts — otherwise the device register path hits an earlier test's closed loop and raises RuntimeError: Event loop is closed.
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


@pytest.fixture
async def clean_bridge_tables(live_api_server: LiveApiServer) -> AsyncIterator[None]:
    """Truncate the device-bridge tables after the test.

    Without this, rows a previous run committed for the same test-user id accumulate across runs and corrupt assert-exact-count tests. Runs in teardown only, before live_api_server disposes the engine (teardown order is the reverse of setup order).
    """
    from app.core.lazy_loader import providers

    yield

    engine = await providers.aget("postgresql_engine")
    if engine is None:
        return
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE bridge_device_mcp_servers, bridge_devices CASCADE"))
    except ProgrammingError:
        # First-ever run against a fresh DB where no device-bridge test has
        # created the tables yet — nothing to clean up.
        pass


@pytest.fixture
def make_conversation(
    conversation_owners: ConversationOwners,
) -> Callable[..., Awaitable[str]]:
    """Seed a Postgres conversation through the repository: its owner's users row, its head, then any messages as entries.

    A datetime passed for createdAt is normalized to the ISO string production stores.
    """

    async def _make(user_id: str, conv_id: str | None = None, **overrides: object) -> str:
        await conversation_owners.own(user_id)
        conv_id = conv_id or f"conv_{new_object_id()}"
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
        await log_history(conv_id, user_id, cast(Sequence[Mapping[str, str]], messages))
        return conv_id

    return _make


@pytest.fixture
async def make_pro_subscription(real_redis: Redis, pg_engine: AsyncEngine):
    """Make a user PRO for the paid-only gate, in real storage.

    Writes both halves of PRO state: the subscriptions row in Postgres (what production reads, with the bare users row its foreign key needs) and the Redis plan-cache entry get_cached_plan_type checks first — required because the root conftest.py patches payment_service.get_user_subscription_status to a FREE stub session-wide, which is what a cache miss falls through to. Both are removed afterward so a later test can't inherit a stale PRO.
    """
    seeded: list[str] = []
    engine = pg_engine

    async def _make(user_id: str) -> None:
        await ensure_postgres_user(engine, user_id)
        await subscription_repository.create(
            SubscriptionDocument(
                dodo_subscription_id=f"sub_test_{new_object_id()}",
                user_id=user_id,
                status=SubscriptionStatus.ACTIVE,
            )
        )
        seeded.append(user_id)
        await redis_cache.set(
            f"{SUBSCRIPTION_PLAN_CACHE_PREFIX}{user_id}",
            {"plan_type": PlanType.PRO.value},
            ttl=SUBSCRIPTION_PLAN_CACHE_TTL,
        )

    yield _make

    for user_id in seeded:
        await drop_postgres_user(engine, user_id)
        await real_redis.delete(f"{SUBSCRIPTION_PLAN_CACHE_PREFIX}{user_id}")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Put this directory behind the real-services gate.

    pytest calls this hook with EVERY collected item, so scope the mark to this
    conftest's own directory.
    """

    dir_root = Path(__file__).resolve().parent
    mark_real_services(item for item in items if item.path.is_relative_to(dir_root))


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
async def user_id(make_user: Callable[[], Awaitable[str]]) -> str:
    """Seed a todo owner as a real users row, as require_owner demands; deleting it cascades to its todos."""
    return await make_user()


@pytest.fixture
async def manager(postgres_url: str) -> AsyncIterator[CheckpointerManager]:
    """Yield a real Postgres checkpointer for a comms graph built in the test."""
    mgr = CheckpointerManager(conninfo=postgres_url)
    await mgr.setup()
    yield mgr
    await mgr.close()


@pytest.fixture
async def fresh_database(postgres_url: str) -> AsyncIterator[str]:
    """Create an empty database, as a first deploy or a fresh CI service has, and drop it after."""
    name = f"fresh_{uuid4().hex[:12]}"
    admin = await psycopg.AsyncConnection.connect(postgres_url, autocommit=True)
    try:
        await admin.execute(f'CREATE DATABASE "{name}"')
        yield urlunsplit(urlsplit(postgres_url)._replace(path=f"/{name}"))
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
    finally:
        await admin.close()
