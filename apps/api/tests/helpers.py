"""Shared test utilities for GAIA API tests."""

import asyncio
import base64
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Generator,
    Mapping,
    Sequence,
)
from contextlib import ExitStack, asynccontextmanager, contextmanager
from datetime import UTC, datetime, timedelta, tzinfo
from functools import cache
import hashlib
import hmac
from http.cookies import Morsel, SimpleCookie
from importlib.metadata import version
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import socket
import sys
import time
from types import ModuleType, SimpleNamespace
from typing import Any, ClassVar, ParamSpec, Self, TypedDict, TypeVar, cast, override
from unittest.mock import AsyncMock, MagicMock, NonCallableMock, _Call, patch
from urllib.parse import SplitResult, urlsplit, urlunsplit
import zoneinfo

from alembic import command
from arq.connections import ArqRedis
from arq.jobs import JobDef
import asyncpg
from composio.types import ToolExecutionResponse
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
import fakeredis.aioredis
import httpx
from langchain.agents.middleware.types import ToolCallRequest
from langchain.tools import ToolRuntime
from langchain_core.language_models import ModelProfile
from langchain_core.language_models.fake_chat_models import (
    FakeMessagesListChatModel,
)
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, ToolCall
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.graph import StateGraph
from langgraph.store.base import SearchOp
from loguru import logger as loguru_logger
from prometheus_client import REGISTRY, CollectorRegistry
from pydantic import Field, SecretStr
from redis.asyncio.client import PubSub
from redis.asyncio.connection import ConnectionPool
import respx
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import NullPool
from starlette.exceptions import HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.types import ASGIApp
import time_machine
import uvicorn
from workos.session import SessionModule

from app.agents.llm.workers_ai import ChatWorkersAI
from app.config.capability_requirements import required_keys
from app.config.deployment import DeploymentKind, baseline_profile
from app.config.rate_limits import RateLimitConfig
from app.config.settings import Settings, settings
from app.constants.analytics import AT_MOST_ONCE_TASK_NAME
from app.constants.auth import SESSION_HINT_COOKIE
from app.constants.chat import ConversationSource
from app.constants.trigger_gates import GateKind
import app.db.postgresql as postgresql_module
from app.db.redis import redis_cache
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversations import conversation_repository
from app.db.schema_migrations import CONNECTION_ATTRIBUTE, alembic_config
from app.db.schema_release import migrate_schema
from app.models.conversation_log_models import LoggedEntry, Reply, ReplySettled, UserMessage
from app.models.conversation_models import LogPage
from app.models.conversation_screen_models import NoticeItem, ScreenItem, UserItem, WorkItem
from app.models.email_verdict_models import EmailVerdictDocument
from app.models.user_models import AuthenticatedUser, UserDocument
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.screen import project_screen
from app.services.hil.jev_client import decisions_url
from app.services.providers.provider_credentials_service import ProviderConfig
from app.services.runtime.secrets_store import fernet_key_from
from app.services.sandbox import execute_token
from app.utils.artifact_utils import FILE_LINKS
from app.utils.auth_utils import session_hint_cookie_domain
from app.utils.file_links import FileLinks
from app.utils.timezone import Timezone
from shared.py.approvals import ActionResult, ApprovalOutcome
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER, ReplyItem, ReplyOutcome, ToolDataEntry
from shared.py.ids import is_object_id, new_object_id
from shared.py.wide_events import log, log_context
from tests import redis_dbs
from tests._harness.waits import never, quiet

#: Where a test deployment serves and opens files: a screen resolves every sandbox path against it.
TEST_FILE_LINKS = FileLinks(api_host="https://api.gaia.test", web_app="https://gaia.test")

#: A well-formed user id with no users row behind it.
UNKNOWN_USER_ID = "6a387b78347776fca38bbd99"


#: A stand-in for a required secret, long enough for every length guard Settings applies.
SETTINGS_STUB = "x" * 64


T = TypeVar("T")


def required_settings_stubs(kind: DeploymentKind) -> dict[str, object]:
    """Return Settings kwargs for ENV=kind with every key its baseline profile requires stubbed."""
    stubs: dict[str, object] = {"ENV": kind}
    for name in required_keys(baseline_profile(kind)):
        stubs[name] = 0 if Settings.model_fields[name].annotation == int | None else SETTINGS_STUB
    return stubs


def bare_envelope(data: dict[str, Any]) -> ToolExecutionResponse:
    """Return a Composio envelope carrying only data: successful and error may be absent."""
    return cast(ToolExecutionResponse, {"data": data})


def unchecked(value: object) -> Any:
    """Return value untyped, for a test that breaks a signature on purpose."""
    return value


def named_tools(*names: str) -> list[BaseTool]:
    """Return a real tool per name, each taking one int, x."""

    def run(x: int) -> str:
        return str(x)

    return [StructuredTool.from_function(run, name=name, description=name) for name in names]


def state_graph(schema: type[object], **schemas: type[object]) -> StateGraph[Any]:
    """Build a StateGraph over a TypedDict schema."""
    # ty cannot match a TypedDict to langgraph's StateLike bound, so the class is called untyped.
    graph_class: Any = StateGraph
    return graph_class(schema, **schemas)


def arq_over(server: fakeredis.aioredis.FakeRedis) -> ArqRedis:
    """Return a real ArqRedis on a fake server's pool."""
    # redis-py types the pool as sync-or-async; an async client's pool is the async one.
    return ArqRedis(pool_or_conn=cast(ConnectionPool, server.connection_pool))


async def disconnect_pool(client: fakeredis.aioredis.FakeRedis) -> None:
    """Disconnect an async client's connection pool."""
    await cast(ConnectionPool, client.connection_pool).disconnect()


def clock_at(moment: datetime) -> type[datetime]:
    """Build a datetime class whose now() is always moment, for a module that must ask for it in UTC."""

    class _Clock(datetime):
        @classmethod
        @override
        def now(cls, tz: tzinfo | None = None) -> Self:
            assert tz is UTC
            return cls.fromtimestamp(moment.timestamp(), tz)

    return _Clock


def last_await(mock: AsyncMock) -> _Call:
    """Return the mock's last awaited call, failing when it never was awaited."""
    assert mock.await_args is not None, f"{mock} was never awaited"
    return mock.await_args


def last_call(mock: NonCallableMock) -> _Call:
    """Return the mock's last call, failing when it never was called."""
    assert mock.call_args is not None, f"{mock} was never called"
    return mock.call_args


def at(value: object, *path: object) -> Any:
    """Walk nested JSON to the value at path; a missing step fails as the plain subscript would."""
    current: Any = value
    for step in path:
        current = current[step]
    return current


def present(value: T | None) -> T:
    """Return value, failing the test when it is None."""
    assert value is not None
    return value


async def users_get(user_id: str) -> UserDocument | None:
    """Stand in for user_repository.get: a non-ObjectId and UNKNOWN_USER_ID name no row."""
    if not is_object_id(user_id) or user_id == UNKNOWN_USER_ID:
        return None
    return UserDocument.model_validate(
        {"email": "user@example.com", "id": user_id, "onboarding": {"completed": True}}
    )


def session_set_cookie(name: str, value: str, max_age: int, *, secure: bool) -> str:
    """Spell the whole Set-Cookie header every session cookie (WorkOS or local) must carry."""
    header = f"{name}={value}; HttpOnly; Max-Age={max_age}; Path=/; SameSite=lax"
    return f"{header}; Secure" if secure else header


def session_set_cookies(name: str, value: str, max_age: int, *, secure: bool) -> list[str]:
    """Spell the Set-Cookie pair a sign-in writes: the session, then its hint on the configured site."""
    domain = session_hint_cookie_domain(settings.HOST, settings.FRONTEND_URL)
    return [
        session_set_cookie(name, value, max_age, secure=secure),
        session_hint_set_cookie(max_age, secure=secure, domain=domain),
    ]


def session_cookie_morsel(set_cookie_headers: list[str], name: str) -> Morsel[str]:
    """Parse the one Set-Cookie header that writes name out of a response's several."""
    (header,) = (h for h in set_cookie_headers if h.startswith(f"{name}="))
    return SimpleCookie(header)[name]


def session_hint_set_cookie(max_age: int, *, secure: bool, domain: str | None = None) -> str:
    """Spell the Set-Cookie header of the signed-in hint that rides with every session cookie."""
    scope = f"; Domain={domain}" if domain else ""
    header = f"{SESSION_HINT_COOKIE}=1{scope}; Max-Age={max_age}; Path=/; SameSite=lax"
    return f"{header}; Secure" if secure else header


def effective_limit(config: RateLimitConfig, period: str) -> float:
    """Compute a comparable allowance for a period under RateLimitConfig's 0-semantics.

    0 is overloaded: a tier with BOTH periods 0 has no access at all
    (returns 0.0); otherwise a period of 0 means that period is uncapped
    (returns math.inf). Lets free and pro allowances be ordered directly
    despite 0 meaning either "no access" or "unlimited" by context.
    """
    if config.day <= 0 and config.month <= 0:
        return 0.0
    value = getattr(config, period)
    return math.inf if value <= 0 else float(value)


def rate_limit_detail(exc: HTTPException) -> dict[str, str]:
    """Return a 429's detail, which the rate-limit exceptions always build as a dict."""
    assert isinstance(exc.detail, dict)
    return exc.detail


#: The system may offer a released port again before its first taker binds it.
_PICKED_PORTS: set[int] = set()


def pick_free_port() -> int:
    """Return an OS-assigned port, released for the caller to bind and never picked twice in this process.

    For tests that need a real bound TCP port (a live uvicorn server an
    external process can actually dial into), not an in-process ASGI transport.
    """
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port: int = s.getsockname()[1]
        if port not in _PICKED_PORTS:
            _PICKED_PORTS.add(port)
            return port


# The mutation lane runs a copy of apps/api outside the repo and says where the repo is.
REPO_ROOT = Path(os.environ.get("GAIA_REPO_ROOT") or Path(__file__).resolve().parents[3])
LLM_STUB_DIR = REPO_ROOT / "tools" / "llm-stub"


def load_llm_stub_module(name: str) -> ModuleType:
    """Load one of tools/llm-stub's stdlib-only modules under its own name, as its siblings import it."""
    spec = importlib.util.spec_from_file_location(name, LLM_STUB_DIR / f"{name}.py")
    if spec is None or spec.loader is None:
        raise RuntimeError(f"tools/llm-stub/{name}.py is missing")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class LedgerFacts(TypedDict):
    """A ledger row's outcome and action, as ledger_facts sets them."""

    outcome: ApprovalOutcome | None
    action: ActionResult | None


def ledger_facts(ended: ApprovalOutcome | ActionResult | None) -> LedgerFacts:
    """Return a ledger row's outcome and action for one fact: an action result implies approved."""
    if isinstance(ended, ActionResult):
        return {"outcome": ApprovalOutcome.APPROVED, "action": ended}
    return {"outcome": ended, "action": None}


async def published_broadcasts(pubsub: PubSub, user_id: str) -> list[dict[str, object]]:
    """Every WebSocket broadcast to user_id that reached the subscribed channel within a second.

    Pub/Sub ignores the Redis db, so the channel also carries every other process's broadcasts.
    """
    published: list[dict[str, object]] = []
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 1
    while loop.time() < deadline:
        # The subscribe ack also reads as None, so None never means the channel is done.
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.1)
        if message is not None and (broadcast := json.loads(message["data"]))["user_id"] == user_id:
            published.append(broadcast)
    return published


#: The lane's own stores, read before a test's process is pointed at its worker's (tests/conftest.py).
_LANE_REDIS_URL = os.environ["REDIS_URL"]
_LANE_POSTGRES_URL = os.environ["DATABASE_URL"]


def worker_name() -> str:
    """Return the xdist or forked worker running this process; gw0 when the run has none."""
    return os.environ.get("PYTEST_XDIST_WORKER", "gw0")


def worker_redis_url() -> str:
    """Return the lane's Redis on the logical database only this worker uses, which is safe to flush.

    Never 0 (the app's live DB): every URL lands in a block of 24 DBs starting at
    GAIA_REDIS_DB_BASE (default 8), one per worker, a pinned DB only shifting where the
    rotation starts. Setting the base to 8 + lane*32 gives each CI lane its own 32-DB
    stripe on one shared Redis (scripts/ci/test-services.sh).
    """
    parts = urlsplit(_LANE_REDIS_URL)
    pinned = parts.path.lstrip("/")
    db = redis_dbs.worker_db(int(pinned or 0), int(worker_name().removeprefix("gw")))
    return urlunsplit(parts._replace(path=f"/{db}"))


#: Which checkout runs the suite: two worktrees' runs on one lane would wipe each other's rows.
_CHECKOUT = hashlib.sha256(str(Path(__file__).resolve().parents[3]).encode()).hexdigest()[:8]
_migrated_databases: set[str] = set()


def worker_database_url(purpose: str) -> str:
    """Return a database beside the lane's that only this checkout's xdist worker uses for purpose."""
    parts = urlsplit(_LANE_POSTGRES_URL)
    return urlunsplit(parts._replace(path=f"{parts.path}_{purpose}_{_CHECKOUT}_{worker_name()}"))


async def recreate_migrated_database(url: str) -> None:
    """Drop url's database, then create it again and migrate it to head: what was in it is gone."""
    await drop_database(url)
    await ensure_migrated_database(url)


async def drop_database(url: str) -> None:
    """Drop url's database if it exists, closing whatever is connected to it."""
    parts = urlsplit(url)
    admin = await asyncpg.connect(urlunsplit(parts._replace(path="/postgres", query="")))
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{parts.path.lstrip("/")}" WITH (FORCE)')
    finally:
        await admin.close()
    _migrated_databases.discard(url)


async def _create_database_if_missing(url: str) -> None:
    parts = urlsplit(url)
    name = parts.path.lstrip("/")
    admin = await asyncpg.connect(urlunsplit(parts._replace(path="/postgres", query="")))
    try:
        if not await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
            await admin.execute(f'CREATE DATABASE "{name}"')
    finally:
        await admin.close()


async def migrate_database(url: str, revision: str, *, down: bool = False) -> None:
    """Upgrade, or with down downgrade, url's database to revision in one transaction."""

    def run(connection: Connection) -> None:
        config = alembic_config()
        config.attributes[CONNECTION_ATTRIBUTE] = connection
        (command.downgrade if down else command.upgrade)(config, revision)

    engine = postgresql_module.create_postgres_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(run)
    finally:
        await engine.dispose()


@asynccontextmanager
async def database_at_revision(purpose: str, revision: str) -> AsyncGenerator[str]:
    """Yield the url of a fresh database migrated only to revision, dropped on exit."""
    url = worker_database_url(purpose)
    await drop_database(url)
    await _create_database_if_missing(url)
    await migrate_database(url, revision)
    try:
        yield url
    finally:
        await drop_database(url)


def create_test_engine(url: str, *, pooled: bool = True) -> AsyncEngine:
    """Build an engine on url; pooled reuses connections, whose SCRAM login costs ~35 ms of CPU each.

    Only a test that reads settings a connection takes at login (ALTER ROLE, ALTER DATABASE) needs
    a connection per operation.
    """
    if pooled:
        return postgresql_module.create_postgres_engine(url, max_overflow=-1)
    return postgresql_module.create_postgres_engine(url, poolclass=NullPool)


_TEMPLATE_LOCK_ID = 748_291_043


@cache
def _schema_digest() -> str:
    """Hash everything migrate_schema's result comes from: the db package, LangGraph's setup and its version."""
    app = Path(__file__).resolve().parents[1] / "app"
    sources = [
        *sorted((app / "db").rglob("*.py")),
        app / "agents/core/graph_builder/checkpointer_manager.py",
        app / "constants/db.py",
    ]
    digest = hashlib.sha256(version("langgraph-checkpoint-postgres").encode())
    for source in sources:
        digest.update(f"\0{source.relative_to(app)}\0".encode())
        digest.update(source.read_bytes())
    return digest.hexdigest()


async def _is_migrated(admin: asyncpg.Connection, name: str) -> bool:
    """Say whether the database exists and this schema code built it."""
    stamp = await admin.fetchval(
        "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = $1", name
    )
    return bool(stamp == _schema_digest())


async def _stamp_migrated(admin: asyncpg.Connection, name: str) -> None:
    await admin.execute(f"COMMENT ON DATABASE \"{name}\" IS '{_schema_digest()}'")


async def ensure_migrated_database(url: str) -> None:
    """Create url's database when it is missing and migrate it as a release does, once per schema.

    A mutant's child is a new process, and re-running every migration's no-op was most of its
    time: the database carries the digest of the schema code that built it. Databases are cloned
    from one migrated template per checkout, so parallel workers run the migrations once.
    """
    if url in _migrated_databases:
        return
    parts = urlsplit(url)
    name = parts.path.lstrip("/")
    lane_db = urlsplit(_LANE_POSTGRES_URL).path.lstrip("/")
    template_name = f"{lane_db}_tpl_{_CHECKOUT}"
    admin = await asyncpg.connect(urlunsplit(parts._replace(path="/postgres", query="")))
    try:
        if not await _is_migrated(admin, name):
            if await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
                await migrate_schema(url)
            else:
                await admin.execute("SELECT pg_advisory_lock($1)", _TEMPLATE_LOCK_ID)
                try:
                    if not await _is_migrated(admin, template_name):
                        await _build_template(admin, template_name, parts)
                    await admin.execute(f'CREATE DATABASE "{name}" TEMPLATE "{template_name}"')
                finally:
                    await admin.execute("SELECT pg_advisory_unlock($1)", _TEMPLATE_LOCK_ID)
            await _stamp_migrated(admin, name)
    finally:
        await admin.close()
    _migrated_databases.add(url)


async def _build_template(admin: asyncpg.Connection, name: str, parts: SplitResult) -> None:
    """Migrate a new template; one an older schema left is dropped, or its clones would be behind."""
    await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    await admin.execute(f'CREATE DATABASE "{name}"')
    await migrate_schema(urlunsplit(parts._replace(path=f"/{name}")))
    await _stamp_migrated(admin, name)


@contextmanager
def trigger_gate_seams(tz: Timezone, *, now: datetime | None = None) -> Generator[SimpleNamespace]:
    """Serve JEV at its Decisions URL and pin what decide_gate reads beside it: key, flag, PostHog, clock.

    Every gate kind is enforced, so a verdict is what the gate decided; a shadow test narrows it.
    Without now, the caller moves the clock.
    """
    gate = "app.services.triggers.trigger_gate"
    with (
        ExitStack() as clock,
        respx.mock(assert_all_called=False) as router,
        patch(
            "app.services.hil.jev_client.resolve",
            AsyncMock(return_value=ProviderConfig(api_key="or-key")),  # pragma: allowlist secret
        ),
        patch(f"{gate}.is_trigger_gates_enforced", AsyncMock(return_value=True)) as enforced,
        patch("app.models.trigger_gate_models.ENFORCED_GATE_KINDS", frozenset(GateKind)),
        patch(f"{gate}.capture", MagicMock()) as capture,
        # The owner quiet hours read once: their clock and hours (the default until set on owner).
        patch("app.services.quiet_hours.user_repository") as users,
        patch(f"{gate}.user_wrote_in_thread", AsyncMock(return_value=True)) as wrote,
        patch(f"{gate}.workflow_repository.remember_gate_skip", AsyncMock()) as workflow_skips,
        patch(
            f"{gate}.todo_repository.remember_subscription_gate_skip", AsyncMock()
        ) as watch_skips,
        # What memory knows about the user, which the email verdict reads; none unless set.
        patch(
            "app.services.mail.email_verdict.memory_engine.get_core_context",
            AsyncMock(return_value=""),
        ) as core,
        patch(
            "app.services.mail.email_verdict.email_verdict_repository", FakeEmailVerdicts()
        ) as verdicts,
    ):
        if now is not None:
            clock.enter_context(time_machine.travel(now, tick=False))
        owner = UserDocument(
            email="user@example.com", id="d052d5912053f4603f062863", timezone=tz.value
        )
        users.get = AsyncMock(return_value=owner)
        yield SimpleNamespace(
            jev=router.post(decisions_url(None)),
            enforced=enforced,
            capture=capture,
            owner=owner,
            owner_read=users.get,
            wrote=wrote,
            workflow_skips=workflow_skips,
            watch_skips=watch_skips,
            core=core,
            verdicts=verdicts,
        )


class FakeEmailVerdicts:
    """email_verdict_repository in memory, keyed as its unique index is: (user_id, message_id)."""

    def __init__(self) -> None:
        self.kept: dict[tuple[str, str], EmailVerdictDocument] = {}

    async def get(self, message_id: str, *, user_id: str) -> EmailVerdictDocument | None:
        return self.kept.get((user_id, message_id))

    async def keep(self, verdict: EmailVerdictDocument) -> None:
        self.kept[verdict.user_id, verdict.message_id] = verdict


# JEV answers, as P(true) per judgment, that the decision table reads as each bucket.
_BUCKET_ANSWERS: Mapping[str, Mapping[str, float]] = {
    "reply": {
        "is_person": 0.95,
        "asks_user": 0.9,
        "reports_issue": 0.1,
        "official": 0.05,
        "relevant": 0.8,
        "bulk": 0.05,
        "deadline_or_person": 0.05,
    },
    "act": {
        "is_person": 0.05,
        "asks_user": 0.9,
        "reports_issue": 0.95,
        "official": 0.05,
        "relevant": 0.6,
        "bulk": 0.1,
        "deadline_or_person": 0.9,
    },
    "fyi": {
        "is_person": 0.05,
        "asks_user": 0.05,
        "reports_issue": 0.05,
        "official": 0.05,
        "relevant": 0.9,
        "bulk": 0.05,
        "deadline_or_person": 0.05,
    },
    "junk": {
        "is_person": 0.05,
        "asks_user": 0.05,
        "reports_issue": 0.05,
        "official": 0.05,
        "relevant": 0.05,
        "bulk": 0.05,
        "deadline_or_person": 0.05,
    },
    "unsure": {
        "is_person": 0.05,
        "asks_user": 0.5,
        "reports_issue": 0.05,
        "official": 0.05,
        "relevant": 0.5,
        "bulk": 0.5,
        "deadline_or_person": 0.05,
    },
}


def email_verdict_answers(
    bucket: str,
    overrides: Mapping[str, float] | None = None,
    *,
    can_wait: float = 1.0,
    leaning: str = "meeting",
) -> dict[str, object]:
    """Return a Decisions body the email verdict reads as bucket, and its urgent answer; overrides win."""
    answers: dict[str, object] = {
        judgment: {"type": "noul", "noul": p}
        for judgment, p in {**_BUCKET_ANSWERS[bucket], **(overrides or {})}.items()
    }
    answers["urgent"] = {
        "type": "choice",
        "choice": "can_wait" if can_wait >= 0.5 else leaning,
        "probabilities": {"can_wait": can_wait, leaning: 1 - can_wait},
    }
    return {"answers": answers}


def reaction_answers(
    *, upset: float = 0.0, task: float = 1.0, sign_off: float = 0.0, emoji: str = "🔎"
) -> dict[str, object]:
    """Return a Decisions body for the instant reaction's three questions; needs_words takes the rest."""
    kinds: dict[str, float] = {
        "task": task,
        "sign_off": sign_off,
        "needs_words": round(1.0 - task - sign_off, 6),
    }
    top_kind = max(kinds, key=kinds.__getitem__)
    return {
        "answers": {
            "upset": {"type": "noul", "noul": upset},
            "kind": {
                "type": "choice",
                "choice": top_kind,
                "probabilities": kinds,
            },
            "emoji": {"type": "choice", "choice": emoji, "probabilities": {emoji: 1.0}},
        }
    }


@contextmanager
def local_timezone(tz_name: str) -> Generator[None]:
    """Run the body with the process local timezone set, restoring it afterwards.

    datetime.now reads the local zone and datetime.now(UTC) does not, so a test
    that has to tell the two apart has to run where they differ. Asia/Kolkata
    is UTC+5:30, so anything near midnight separates them.
    """
    zoneinfo.ZoneInfo(tz_name)  # fail loudly on a zone this box does not have
    original = os.environ.get("TZ")
    try:
        os.environ["TZ"] = tz_name
        if hasattr(time, "tzset"):
            time.tzset()
        yield
    finally:
        if original is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original
        if hasattr(time, "tzset"):
            time.tzset()


async def stored_conversation(conversation_id: str) -> dict[str, Any] | None:
    """Read a stored conversation with its screen items, as a load projects them from its entries."""
    owner = (await conversation_repository.owners_of([conversation_id])).get(conversation_id)
    doc = (
        None if owner is None else await conversation_repository.get(conversation_id, user_id=owner)
    )
    if doc is None:
        return None
    items = [item.model_dump(mode="json") for item in shown_items(conversation_id, doc)]
    return {**doc.model_dump(), "items": items}


def shown_items(conversation_id: str, page: LogPage) -> list[ScreenItem]:
    """Project a read page of entries into the screen items a load serves."""
    return project_screen(conversation_id, page.entries, FILE_LINKS)


def item_text(item: ScreenItem) -> str:
    """Return the words an item shows: the user's message, a reply's or a notice's bubbles, else none."""
    match item:
        case UserItem(message=message):
            return message.text
        case ReplyItem(bubbles=bubbles) | NoticeItem(bubbles=bubbles):
            return NEW_MESSAGE_BREAKER.join(bubbles)
        case _:
            return ""


def item_cards(item: ScreenItem) -> tuple[ToolDataEntry, ...]:
    """Return the cards an item shows."""
    match item:
        case ReplyItem(tool_data=cards) | WorkItem(tool_data=cards) | NoticeItem(tool_data=cards):
            return cards
        case _:
            return ()


def worker_rabbitmq_url(base_url: str) -> str:
    """Return base_url on this xdist worker's own vhost, <GAIA_RABBITMQ_VHOST_BASE>_gw<n>.

    scripts/ci/test-services.sh provisions GAIA_RABBITMQ_WORKER_VHOSTS of them and publishes
    both: a browser stack's bot is the one consumer of its outbound queue, so stacks sharing
    a vhost took each other's deliveries. A vhost it never made fails here, by name.
    """
    base = _prepared_by_test_services("GAIA_RABBITMQ_VHOST_BASE")
    count = int(_prepared_by_test_services("GAIA_RABBITMQ_WORKER_VHOSTS"))
    worker = worker_name()
    if int(worker.removeprefix("gw")) >= count:
        raise RuntimeError(
            f"xdist worker {worker} has no RabbitMQ vhost: test-services.sh made {count}"
        )
    return urlsplit(base_url)._replace(path=f"/{base}_{worker}").geturl()


def _prepared_by_test_services(variable: str) -> str:
    value = os.environ.get(variable)
    if not value:
        raise RuntimeError(
            f"{variable} is unset: run the test through scripts/ci/test-services.sh "
            "(mise test:one:services), which prepares the lane and publishes it"
        )
    return value


class BindableToolsFakeModel(FakeMessagesListChatModel):
    """Fake chat model whose pre-programmed responses survive bind_tools().

    langchain-core >= 1.4 implements bind_tools on FakeMessagesListChatModel
    itself (delegating through bind), so no override is needed here anymore.
    Production code (create_agent.py) binds tools before every invocation;
    the returned RunnableBinding still routes ainvoke back into this fake,
    which answers from the messages it is shown.

    Every real chat LLM carries a context-window profile (init_*_llm pin it);
    fractional-token middleware raises without one, so the default here keeps
    graph-building tests on the same contract.
    """

    # bind_tools() override stays on purpose: the inherited implementation
    # returns a NEW RunnableBinding, but callers rely on the fake staying the same object.
    profile: ModelProfile | None = Field(default=ModelProfile(max_input_tokens=100_000))

    def bind_tools(self, tools: Any, **kwargs: Any) -> "BindableToolsFakeModel":
        return self


#: One (namespace, mode, payload) triple of a graph's astream(subgraphs=True).
GraphStreamEvent = tuple[tuple[str, ...], str, Any]


class ScriptedGraph:
    """A graph whose astream replays exactly the events handed to it.

    Drives the real stream translator (payloads_for_stream_event) over shapes a
    real model wire never produces: an id-less message, a tool call announced
    before its text, arguments that never parse, a retraction mid-node.
    """

    def __init__(self, events: Sequence[tuple[Any, ...]]) -> None:
        self._events = events

    def astream(self, *_args: Any, **_kwargs: Any) -> AsyncGenerator[tuple[Any, ...], None]:
        events = self._events

        async def stream() -> AsyncGenerator[tuple[Any, ...], None]:
            for event in events:
                yield event

        return stream()


def message_chunk_event(
    *, message_id: str | None, content: str = "", **kwargs: Any
) -> GraphStreamEvent:
    """Build a messages-mode event carrying one assistant chunk."""
    return ((), "messages", (AIMessageChunk(id=message_id, content=content, **kwargs), {}))


def agent_update_event(message: AIMessage) -> GraphStreamEvent:
    """Build an updates-mode event closing the agent node with message as its reply."""
    return ((), "updates", {"agent": {"messages": [message]}})


def create_fake_llm(responses: list[str]) -> BindableToolsFakeModel:
    return BindableToolsFakeModel(responses=[AIMessage(content=r) for r in responses])


def create_fake_llm_with_tool_calls(
    tool_calls_then_response: list[dict[str, Any] | str],
) -> BindableToolsFakeModel:
    messages: list[BaseMessage] = []
    for item in tool_calls_then_response:
        if isinstance(item, dict):
            messages.append(AIMessage(content="", tool_calls=[item]))
        else:
            messages.append(AIMessage(content=item))
    return BindableToolsFakeModel(responses=messages)


class SilentAfterStream(httpx.AsyncByteStream):
    """A streamed reply that sends its frames, each after before_frame, then holds the socket open sending nothing."""

    def __init__(
        self,
        *frames: bytes,
        before_frame: Callable[[], Awaitable[None]] = quiet,
        silent: Callable[[], Awaitable[None]] = never,
    ) -> None:
        self._frames = frames
        self._before_frame = before_frame
        self._silent = silent

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for frame in self._frames:
            await self._before_frame()
            yield frame
        await self._silent()
        await never()
        yield b""


def sse_response(stream: httpx.AsyncByteStream) -> httpx.Response:
    """Wrap a byte stream as a 200 text/event-stream reply."""
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=stream)


def workers_ai_over(
    replies: list[httpx.Response],
    *,
    streaming: bool = True,
    before_reply: Callable[[], Awaitable[None]] = quiet,
) -> tuple[ChatWorkersAI, list[int]]:
    """Build a real ChatWorkersAI whose requests get replies in order, after before_reply; also return the request count."""
    requests_served = [0]

    async def _reply(_request: httpx.Request) -> httpx.Response:
        requests_served[0] += 1
        await before_reply()
        return replies.pop(0)

    llm = ChatWorkersAI(
        model="@cf/test/model",
        api_key=SecretStr("k"),
        base_url="https://api.cloudflare.com/client/v4/accounts/a/ai/v1",
        streaming=streaming,
        max_retries=0,
        http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(_reply)),
    )
    return llm, requests_served


class PassthroughFakeLLM:
    """Base for hand-rolled fake LLMs that create_agent drives directly.

    create_agent reshapes the model before every call (with_config,
    bind_tools, bind); each returns a new runnable in production,
    so these hand themselves back once here — subclasses write only ainvoke.
    Duck-typed rather than a BaseChatModel subclass so these answer from the
    messages they are shown, unlike FakeMessagesListChatModel's fixed list.
    Carries _llm_type and profile, the two attributes production middleware
    reads without invoking.
    """

    _llm_type = "passthrough-fake"
    profile: ClassVar[dict[str, Any]] = {"max_input_tokens": 100_000}

    def with_config(self, _config: Any = None, **_kwargs: Any) -> "PassthroughFakeLLM":
        return self

    def bind_tools(self, _tools: Any, **_kwargs: Any) -> "PassthroughFakeLLM":
        return self

    def bind(self, **_kwargs: Any) -> "PassthroughFakeLLM":
        return self


def assert_tool_called(messages: list[BaseMessage], tool_name: str) -> None:
    tool_calls = extract_tool_calls(messages)
    names = [tc["name"] for tc in tool_calls]
    assert tool_name in names, f"Tool '{tool_name}' not found in tool calls. Found: {names}"


def extract_tool_calls(messages: list[BaseMessage]) -> list[ToolCall]:
    tool_calls: list[ToolCall] = []
    for msg in messages:
        if isinstance(msg, AIMessage) and msg.tool_calls:
            tool_calls.extend(msg.tool_calls)
    return tool_calls


class MockAuthMiddleware(BaseHTTPMiddleware):
    """Injects a test user into request.state, standing in for WorkOSAuthMiddleware.

    WorkOS SSO can't be driven headlessly in a test, so every API-level test in
    this repo that needs "a signed-in user" swaps this in for the real auth
    middleware instead (see tests/integration/api/conftest.py and
    tests/integration/real/conftest.py). It does not touch any of the business logic
    under test — only the login step no automated test can perform for real.
    """

    def __init__(self, app, user: AuthenticatedUser):
        super().__init__(app)
        self._user = user

    async def dispatch(self, request: Request, call_next):
        request.state.authenticated = True
        request.state.user = self._user
        return await call_next(request)


class NoAuthMiddleware(BaseHTTPMiddleware):
    """Sets request.state to unauthenticated, for testing 401 responses."""

    async def dispatch(self, request: Request, call_next):
        request.state.authenticated = False
        request.state.user = None
        return await call_next(request)


class HeaderDrivenAuthMiddleware(BaseHTTPMiddleware):
    """Test-only stand-in for WorkOSAuthMiddleware that trusts an X-Test-User-Id header.

    Unlike MockAuthMiddleware (one fixed user baked in at app-construction
    time), this lets a single live server be hit as several different
    signed-in users by varying a request header per call.
    """

    async def dispatch(self, request: Request, call_next):
        user_id = request.headers.get("x-test-user-id")
        if user_id:
            request.state.authenticated = True
            request.state.user = AuthenticatedUser(
                user_id=user_id, auth_provider="workos", email=f"{user_id}@test.local"
            )
        else:
            request.state.authenticated = False
            request.state.user = None
        return await call_next(request)


class AssertNumDbCalls:
    """Assert exactly N SQL statements executed inside the block (Django's assertNumQueries pattern).

    Listens for SQLAlchemy before_cursor_execute on the given engine (sync or
    async) and dumps every captured statement on mismatch. warmup excludes
    the first statements that only establish the pool.
    """

    def __init__(self, expected: int, engine: Any, *, warmup: int = 0) -> None:
        self.expected = expected
        self.engine = engine
        self.warmup = warmup
        self.statements: list[str] = []

    def _record(
        self,
        _conn: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: Any,
    ) -> None:
        self.statements.append(statement)

    def __enter__(self) -> "AssertNumDbCalls":
        from sqlalchemy import event

        event.listen(self.engine, "before_cursor_execute", self._record)
        return self

    def __exit__(self, *_exc: object) -> None:
        from sqlalchemy import event

        event.remove(self.engine, "before_cursor_execute", self._record)
        actual = max(0, len(self.statements) - self.warmup)
        assert actual == self.expected, (
            f"expected {self.expected} DB query(ies), got {actual}:\n"
            + "\n".join(f"  {statement}" for statement in self.statements)
        )


def assert_num_db_calls(expected: int, engine: Any, *, warmup: int = 0) -> AssertNumDbCalls:
    """Context manager: fail if the block runs anything but expected SQL statements against engine.

    Attach to a real engine at the repository layer — N+1 and
    accidental-query regressions die here.
    """
    return AssertNumDbCalls(expected, engine, warmup=warmup)


class WideEventRecorder:
    """Captures every wide event a boundary flushes through the loguru sink.

    log.get() only ever sees the INNERMOST open boundary, so it cannot read
    fields a nested wide_task owns — and a fire-and-forget task that opens
    its own boundary (memory ingestion, ARQ jobs) is exactly that case. This
    stands in for the sink instead, so the assertion reads the event the code
    actually emitted:

        recorder = WideEventRecorder()
        with patch("shared.py.wide_events._loguru", recorder):
            await work()
        assert recorder.event("memory_retain")["memory_ingest"] == {...}
    """

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self._ctx: dict[str, Any] = {}

    def bind(self, **kwargs: Any) -> "WideEventRecorder":
        self._ctx = kwargs
        return self

    def log(self, level: str, message: str) -> None:
        self.events.append({**self._ctx, "_message": message})

    def opt(self, **kwargs: Any) -> "WideEventRecorder":
        return self

    def __getattr__(self, name: str) -> Any:
        return lambda *a, **k: None

    def event(self, task: str) -> dict[str, Any]:
        """Return the single event emitted by the wide_task/log_context named task.

        Raises if that boundary emitted nothing or emitted twice.
        """
        matches = [event for event in self.events if event.get("task") == task]
        if len(matches) != 1:
            raise AssertionError(
                f"expected exactly one {task!r} event, got {len(matches)}; "
                f"emitted: {[event.get('task') for event in self.events]}"
            )
        return matches[0]


# The credential store's key in tests (the credential_key fixture): the hermetic env's is no 32-byte key.
TEST_CREDENTIAL_KEY = Fernet.generate_key().decode()


@contextmanager
def emitted_log_records() -> Generator[list[dict[str, Any]]]:
    """Collect every record the real loguru sink is handed, as the JSON sink serializes it."""
    records: list[dict[str, Any]] = []
    sink_id = loguru_logger.add(
        lambda line: records.append(json.loads(line)["record"]), serialize=True, level="DEBUG"
    )
    try:
        yield records
    finally:
        loguru_logger.remove(sink_id)


@asynccontextmanager
async def captured_wide_event(operation: str = "test") -> AsyncGenerator[dict[str, Any]]:
    """Run a block inside a real wide-event boundary, exposing its live fields.

    log.warning/log.error append to the event's warnings/errors only inside
    a boundary — outside one every write is discarded — so this is what a
    test needs to prove a swallowed failure is actually observable.
    """
    async with log_context(operation):
        yield log.get()


def series_labels(sample_name: str, registry: CollectorRegistry = REGISTRY) -> set[tuple[str, ...]]:
    """Return the label values, in label order, of every series a registry serves under a sample name."""
    return {
        tuple(sample.labels.values())
        for family in registry.collect()
        for sample in family.samples
        if sample.name == sample_name
    }


#: The CDP URL of the fake Browser-Use sessions the patch tests drive.
OBSCURA_TEST_CDP_URL = "ws://obscura.test:9300/devtools/browser/run-1"


#: How long a test's in-process ASGI server gets to start listening.
_ASGI_STARTUP_TIMEOUT_SECONDS = 5


@asynccontextmanager
async def serve_asgi(app: ASGIApp) -> AsyncGenerator[str]:
    """Serve an ASGI app on a port the OS picks; yield its base URL.

    Binding port 0 leaves no window for another process to take a pre-picked
    port, and a server that never starts fails the test instead of yielding.
    """
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="on")
    )
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(_ASGI_STARTUP_TIMEOUT_SECONDS):
            while not server.started:
                if task.done():
                    task.result()
                    raise RuntimeError("test ASGI server exited before it started")
                await asyncio.sleep(0)
    except BaseException:
        # A server stuck in startup never sees should_exit; cancel it rather than wait forever.
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise
    try:
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


async def drain_at_most_once_sends() -> None:
    """Wait for the gated sends capture spawned, so their outcome is observable."""
    await asyncio.gather(
        *(task for task in asyncio.all_tasks() if task.get_name() == AT_MOST_ONCE_TASK_NAME)
    )


def quiet_hours_excluding_now() -> dict[str, int | bool]:
    """Return a UTC quiet-hours window starting two hours from now, so a send is never held.

    A plain mapping rather than a QuietHours: UserDocument coerces it, and the
    regression lane can still build it against a base revision without the model.
    """
    hour = datetime.now(UTC).hour
    return {"enabled": True, "start_hour": (hour + 2) % 24, "end_hour": (hour + 3) % 24}


def tamper_signature(token: str) -> str:
    """Corrupt the signature segment of a dot-separated signed token.

    Edits the first character: the last base64url one carries padding bits a
    decoder discards, so changing it can leave the signature bytes unchanged.
    """
    head, _, signature = token.rpartition(".")
    replacement = "B" if signature[0] == "A" else "A"
    return f"{head}.{replacement}{signature[1:]}"


def signed_sandbox_token(claims: Mapping[str, object]) -> str:
    """Sign a hand-built sandbox token payload, as a forged or older-shaped token carries it."""
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    return f"{payload}.{execute_token._sign(payload.encode())}"


CREDENTIAL_STORE_SECRET = "unit-test-instance-secret"


class InMemoryCredentialStore:
    """The credential store's Postgres rows, held encrypted in memory exactly as the service reads them."""

    def __init__(self) -> None:
        self.configs: dict[str, ProviderConfig] = {}

    def save(
        self,
        provider: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        account_id: str | None = None,
        api_secret: str | None = None,
    ) -> None:
        self.configs[provider] = ProviderConfig(
            api_key=api_key,
            base_url=base_url,
            model=None,
            preset=None,
            account_id=account_id,
            api_secret=api_secret,
        )

    async def find_by_provider(self, provider: str) -> SimpleNamespace | None:
        config = self.configs.get(provider)
        if config is None:
            return None
        ciphertext = Fernet(fernet_key_from(CREDENTIAL_STORE_SECRET)).encrypt(
            json.dumps(config.model_dump()).encode()
        )
        return SimpleNamespace(provider=provider, data_encrypted=ciphertext.decode())

    async def upsert_encrypted(self, provider: str, data_encrypted: str) -> None:
        plaintext = Fernet(fernet_key_from(CREDENTIAL_STORE_SECRET)).decrypt(data_encrypted)
        self.configs[provider] = ProviderConfig.model_validate_json(plaintext)

    async def delete(self, provider: str) -> bool:
        return self.configs.pop(provider, None) is not None


async def live_through(
    queue: ArqRedis,
    arrivals: Sequence[datetime],
    arrive: Callable[[datetime], Awaitable[object]],
    fire: Callable[[JobDef], Awaitable[object]],
) -> None:
    """Play arrivals and the queue on one clock: each arrival at its moment, each job when due.

    An arrival due with a job goes first. Raises when the queue never empties.
    """
    pending = sorted(arrivals)
    with time_machine.travel(pending[0], tick=False) as clock:
        for _ in range(4 * len(pending) + 8):
            jobs = sorted(await queue.queued_jobs(), key=lambda job: present(job.score))
            due = datetime.fromtimestamp(present(jobs[0].score) / 1000, UTC) if jobs else None
            if pending and (due is None or pending[0] <= due):
                clock.move_to(pending[0])
                await arrive(pending.pop(0))
            elif due is not None:
                clock.move_to(due)
                await fire(jobs[0])
            else:
                return
    raise AssertionError(f"the queue never emptied: {await queue.queued_jobs()}")


def tool_call_request(
    tool_call: ToolCall,
    *,
    configurable: dict[str, object] | None = None,
    state: dict[str, object] | None = None,
) -> ToolCallRequest:
    """Build the request middleware sees for one tool call, run under configurable."""
    return ToolCallRequest(
        tool_call=tool_call,
        tool=None,
        state=state,
        runtime=ToolRuntime(
            state=state or {},
            context=None,
            config={"configurable": configurable or {}},
            stream_writer=lambda _chunk: None,
            tool_call_id=tool_call["id"],
            store=None,
        ),
    )


FAKE_SANDBOX_ID = "sbx-9"


def fake_sandbox(run: AsyncMock | None = None) -> AsyncMock:
    """Build a sandbox whose commands.run is run (default: exit 0, "ok") and whose file calls are awaitable."""
    sbx = AsyncMock()
    sbx.sandbox_id = FAKE_SANDBOX_ID
    sbx.commands = SimpleNamespace(
        run=run or AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
    )
    sbx.files = AsyncMock()
    return sbx


def acquire_yielding(sbx: object) -> MagicMock:
    """Stand in for acquire_sandbox: every call opens a context that yields sbx."""
    manager = MagicMock()
    manager.__aenter__ = AsyncMock(return_value=sbx)
    manager.__aexit__ = AsyncMock(return_value=False)
    return MagicMock(return_value=manager)


# ---------------------------------------------------------------------------
# JWT forging: stdlib HMAC, so a token test never trusts the library it tests
# ---------------------------------------------------------------------------

_HMAC_HASHES = {"HS256": hashlib.sha256, "HS384": hashlib.sha384, "HS512": hashlib.sha512}

# Tokens minted by python-jose 3.5.0, the JWT library before PyJWT, exp 2100-01-01:
# a token issued before that swap stays live after the deploy and must still verify.
JOSE_AGENT_DEVICE_SECRET = "jose-fixture-agent-secret-" + "x" * 16  # pragma: allowlist secret
JOSE_MINTED_AGENT_TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1LWpvc2UiLCJyb2xlIjoiYWdlbnQiLCJleHAiOjQxMDI0NDQ4MDAsImlhdCI6MTc5MzcwMDAwMH0.Mv_SlZ6pQl8tr-LTEZjIKq9PUHg_8qLpdwjLhiSUhCs"  # gitleaks:allow — signed with a test secret
JOSE_MINTED_DEVICE_TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1LWpvc2UiLCJkZXZpY2VfaWQiOiJkZXYtam9zZSIsImF1ZCI6ImRldmljZS1icmlkZ2UiLCJyb2xlIjoiZGV2aWNlIiwiaWF0IjoxNzkzNzAwMDAwLCJleHAiOjQxMDI0NDQ4MDB9.k1GPpR5z1WmoSx8sk357ksLYY-7fyPIPSuahtijDRfE"  # gitleaks:allow — signed with a test secret
#: Signed with the local-auth tests' TEST_SECRET; sub u-jose, ver 3.
JOSE_MINTED_SESSION_TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1LWpvc2UiLCJleHAiOjQxMDI0NDQ4MDAsImlhdCI6MTc5MzcwMDAwMCwidmVyIjozfQ.EOIx7VzYc3TIr8In4C5e-2gac43qUvlVigEFlkve5DQ"  # gitleaks:allow — signed with a test secret
#: Signed with "a" * 64, the bot tests' BOT_SESSION_TOKEN_SECRET; platform telegram, tg-jose.
JOSE_MINTED_BOT_TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1LWpvc2UiLCJwbGF0Zm9ybSI6InRlbGVncmFtIiwicGxhdGZvcm1fdXNlcl9pZCI6InRnLWpvc2UiLCJyb2xlIjoiYm90IiwiZXhwIjo0MTAyNDQ0ODAwLCJpYXQiOjE3OTM3MDAwMDB9.9xTk_jz9LJ7g3opCxKLlhdSIPuQuVIpSkLcJIa0K8QA"  # gitleaks:allow — signed with a test secret
#: Signed with "x" * 40, the takeover tests' secret; session sess-jose.
JOSE_MINTED_TAKEOVER_TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1LWpvc2UiLCJzZXNzaW9uX2lkIjoic2Vzcy1qb3NlIiwicm9sZSI6ImJyb3dzZXJfdGFrZW92ZXIiLCJleHAiOjQxMDI0NDQ4MDAsImlhdCI6MTc5MzcwMDAwMH0.p3fvSTs2zoH-aCJ5lNoAF5VcGjxrFSkQjSXC_jdUfWM"  # gitleaks:allow — signed with a test secret


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64url_json(value: Mapping[str, object]) -> str:
    return _b64url(json.dumps(value, separators=(",", ":")).encode())


def bot_jwt_claims(user_id: str, platform: str, platform_user_id: str) -> dict[str, object]:
    """Build the claims of a valid bot session JWT that expires in 15 minutes."""
    return {
        "sub": user_id,
        "platform": platform,
        "platform_user_id": platform_user_id,
        "role": "bot",
        "exp": int((datetime.now(UTC) + timedelta(minutes=15)).timestamp()),
    }


def read_jwt(token: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return a compact JWT's header and claims, unverified, without any JWT library."""
    header, claims, _ = token.split(".")
    return _b64url_json_decode(header), _b64url_json_decode(claims)


def _b64url_json_decode(segment: str) -> dict[str, Any]:
    decoded: dict[str, Any] = json.loads(
        base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))
    )
    return decoded


def forge_jwt(
    claims: Mapping[str, object],
    secret: str,
    *,
    alg: str = "HS256",
    header_alg: str | None = None,
    kid: str | None = None,
) -> str:
    """Sign claims as a compact HMAC JWT without any JWT library; header_alg forges the declared alg."""
    header = {"alg": header_alg or alg, "typ": "JWT", **({"kid": kid} if kid else {})}
    signing_input = f"{_b64url_json(header)}.{_b64url_json(claims)}"
    signature = hmac.new(secret.encode(), signing_input.encode(), _HMAC_HASHES[alg]).digest()
    return f"{signing_input}.{_b64url(signature)}"


def forge_rs256_jwt(claims: Mapping[str, object], key: rsa.RSAPrivateKey, *, kid: str) -> str:
    """Sign claims as a compact RS256 JWT with cryptography alone, the shape WorkOS access tokens take."""
    header = {"alg": "RS256", "typ": "JWT", "kid": kid}
    signing_input = f"{_b64url_json(header)}.{_b64url_json(claims)}"
    signature = key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{signing_input}.{_b64url(signature)}"


def rsa_public_jwk(key: rsa.RSAPrivateKey, *, kid: str) -> dict[str, str]:
    """Publish an RSA key's public half as the JWK a JWKS endpoint serves."""
    numbers = key.public_key().public_numbers()

    def b64_int(value: int) -> str:
        return _b64url(value.to_bytes((value.bit_length() + 7) // 8, "big"))

    return {
        "kty": "RSA",
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        "n": b64_int(numbers.n),
        "e": b64_int(numbers.e),
    }


WORKOS_TEST_CLIENT_ID = "client_workos_session_test"
WORKOS_TEST_KID = "sso_oidc_key_pair_test"


def workos_access_token_claims(**overrides: object) -> dict[str, object]:
    """Build the claims of a WorkOS access token that expires in five minutes."""
    now = int(time.time())
    claims: dict[str, object] = {
        "sub": "user_01WORKOS",
        "sid": "session_01WORKOS",
        "iat": now,
        "exp": now + 300,
    }
    return {**claims, **overrides}


def seal_workos_session(access_token: str, cookie_password: str, *, email: str) -> str:
    """Seal an access token into the wos-session cookie value, as WorkOS AuthKit does."""
    user = {
        "object": "user",
        "id": "user_01WORKOS",
        "email": email,
        "email_verified": True,
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    return SessionModule.seal_data(
        {"access_token": access_token, "refresh_token": "refresh_test", "user": user},
        cookie_password,
    )


def hostile_jwts(claims: Mapping[str, object], secret: str) -> dict[str, str]:
    """Every way a token for claims can be wrong while still looking like one, by name."""
    genuine = forge_jwt(claims, secret)
    header, _, signature = genuine.split(".")
    return {
        "expired": forge_jwt({**claims, "exp": int(time.time()) - 60}, secret),
        "wrong_key": forge_jwt(claims, "a-completely-different-secret-" + "z" * 16),
        "alg_none": f"{_b64url_json({'alg': 'none', 'typ': 'JWT'})}.{_b64url_json(claims)}.",
        "other_hmac_alg": forge_jwt(claims, secret, alg="HS512"),
        "asymmetric_alg_header": forge_jwt(claims, secret, header_alg="RS256"),
        "tampered_payload": f"{header}.{_b64url_json({**claims, 'sub': 'intruder'})}.{signature}",
        "garbage": "not-a-jwt",
    }


async def log_history(
    conversation_id: str, user_id: str, messages: Sequence[Mapping[str, str]]
) -> None:
    """Log a finished exchange: each user message, then each bot reply settled as answering them.

    messages are what a client reads back: type ("user" or "bot"), response, and message_id.
    """
    log = ConversationLogStore(conversation_log_repository, lambda: datetime.now(UTC))
    asked: list[LoggedEntry] = []
    for message in messages:
        message_id = message.get("message_id") or f"m-{new_object_id()}"
        if message["type"] == "user":
            said = UserMessage(
                id=message_id, text=message["response"], surface=ConversationSource.WEB
            )
            asked.append((await log.append(conversation_id, user_id, said)).logged)
            continue
        reply = Reply(
            id=f"reply:{message_id}",
            reply_id=message_id,
            attempt_id=f"attempt:{message_id}",
            text=message["response"],
        )
        opened = (await log.append(conversation_id, user_id, reply)).logged
        settle = ReplySettled(
            id=f"settle:{message_id}",
            reply_id=message_id,
            outcome=ReplyOutcome.ANSWERED,
            answers=tuple(logged.entry.id for logged in asked),
            through=asked[-1].seq if asked else opened.seq,
            quote_target=None,
        )
        await log.append(conversation_id, user_id, settle)
        asked = []


async def ensure_postgres_user(engine: AsyncEngine, user_id: str) -> bool:
    """Insert the bare users row a user-owned row's foreign key needs; True when this call made it."""
    async with engine.begin() as connection:
        inserted = await connection.execute(
            text(
                "INSERT INTO users (id, email) VALUES (:id, :email)"
                " ON CONFLICT DO NOTHING RETURNING id"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        return inserted.first() is not None


async def ensure_postgres_conversation(
    engine: AsyncEngine, conversation_id: str, user_id: str
) -> None:
    """Insert the bare conversations head (and its user) a conversation-owned row's foreign key needs."""
    await ensure_postgres_user(engine, user_id)
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO conversations (conversation_id, user_id, source)"
                " VALUES (:conversation_id, :user_id, :source) ON CONFLICT DO NOTHING"
            ),
            {
                "conversation_id": conversation_id,
                "user_id": user_id,
                "source": ConversationSource.WEB.value,
            },
        )


async def drop_postgres_user(engine: AsyncEngine, user_id: str) -> None:
    """Delete a users row and, by cascade, every row it owns."""
    async with engine.begin() as connection:
        await connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})


async def delete_bot_sessions(*platform_user_ids: str) -> None:
    """Delete every bot session of these platform accounts, DMs and channels alike."""
    for session in await bot_session_repository.list_sessions():
        if session.platform_user_id in platform_user_ids:
            await bot_session_repository.delete_by_session_key(session.session_key)


def search_store(answer: Callable[[SearchOp], list[Any]]) -> MagicMock:
    """Build a BaseStore double whose abatch answers each SearchOp with answer(op), in order."""
    store = MagicMock()
    store.abatch = AsyncMock(side_effect=lambda ops: [answer(op) for op in ops])
    return store


def searched_namespaces(store: MagicMock) -> list[tuple[str, ...]]:
    """Return the namespace of every search the double's abatch received."""
    return [op.namespace_prefix for call in store.abatch.await_args_list for op in call.args[0]]


def value_error_match(message: str) -> str:
    """Return the pytest.raises match for a model validator whose ValueError says exactly message."""
    return rf"Value error, {re.escape(message)} \[type=value_error"


_Asked = ParamSpec("_Asked")
_Read = TypeVar("_Read")


def overlapping(
    read: Callable[_Asked, Awaitable[_Read]], callers: int = 2
) -> Callable[_Asked, Awaitable[_Read]]:
    """Wrap an async read so no caller gets its result until every caller has read.

    This is the order a check-then-act race needs; asyncio.gather alone may run the callers one by one.
    """
    barrier = asyncio.Barrier(callers)

    async def meet(*args: _Asked.args, **kwargs: _Asked.kwargs) -> _Read:
        result = await read(*args, **kwargs)
        async with asyncio.timeout(5):
            await barrier.wait()
        return result

    return meet


class DroppingPubSub:
    """A subscription that acknowledges, hands out its queued messages, then loses its connection."""

    def __init__(self, messages: list[object], *, hang: bool = False) -> None:
        self._messages = [{"type": "subscribe", "data": 1}, *messages]
        self._hang = hang
        self.subscribed: list[str] = []
        self.closed = False

    async def subscribe(self, channel: str) -> None:
        self.subscribed.append(channel)

    async def get_message(self, *, timeout: float | None) -> object:
        # A real read that waits forever suspends; one that polls would starve this test.
        assert timeout is None
        if self._messages:
            return self._messages.pop(0)
        if self._hang:
            await asyncio.Event().wait()
        raise ConnectionError("connection lost")

    async def aclose(self) -> None:
        self.closed = True
        raise RuntimeError("socket already closed")


@contextmanager
def subscriptions(*pubsubs: DroppingPubSub) -> Generator[None]:
    """Hand out one of pubsubs per subscribe, in order."""
    queue = list(pubsubs)

    class Client:
        def pubsub(self) -> DroppingPubSub:
            return queue.pop(0)

    with patch.object(redis_cache, "redis", Client()):
        yield


def uuid6_aged(days_ago: float) -> str:
    """Build a LangGraph checkpoint id (uuid6) minted days_ago in the past."""
    age = datetime.now(UTC) - timedelta(days=days_ago) - datetime(1582, 10, 15, tzinfo=UTC)
    ticks = int(age.total_seconds() * 10_000_000)
    high, mid, low = (ticks >> 28) & 0xFFFFFFFF, (ticks >> 12) & 0xFFFF, ticks & 0x0FFF
    return f"{high:08x}-{mid:04x}-6{low:03x}-8001-4f618c253aee"


def composio_webhook_headers(
    body: bytes, webhook_id: str, secret: str, *, sent_at: datetime | None = None
) -> dict[str, str]:
    """Return the headers Composio signs a delivery with, sent now unless sent_at says when."""
    timestamp = str(int((sent_at or datetime.now(UTC)).timestamp()))
    signed = f"{webhook_id}.{timestamp}.".encode() + body
    digest = hmac.new(secret.encode(), signed, hashlib.sha256).digest()
    return {
        "content-type": "application/json",
        "webhook-id": webhook_id,
        "webhook-timestamp": timestamp,
        "webhook-signature": f"v1,{base64.b64encode(digest).decode()}",
    }
