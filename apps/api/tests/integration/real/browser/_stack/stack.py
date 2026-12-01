"""One whole browser stack, and the handles a scenario drives it by.

The API, the ARQ browser worker and two browser hosts (Chrome, and Obscura
behind it) are child processes; the models and the two-origin fixture site are
local servers in this process; the outbound Telegram queue is read
as transcripts. A scenario talks to it the way the Telegram bot does: messages
to /api/v1/bot/messages, followed on the conversation's events stream, and /stop
to /api/v1/bot/reset-session. What a user
opens (the live view, its Done and Cancel, recaps) goes through the self-host
Caddy in front of the API, so it works only where a deployed proxy forwards it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
import os
from pathlib import Path
import secrets
import shutil
import socket
import time
from typing import Any, cast
from urllib.parse import urlsplit
import uuid

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from arq.constants import result_key_prefix
from arq.jobs import deserialize_result
from bson import ObjectId
from cryptography.fernet import Fernet
import httpx
import psutil
from pydantic import SecretStr
import pytest
from redis.asyncio import Redis
from scripts.evals.core.live_chat import TurnReader, follow
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.agents.core.background.executor_queue import get_lock_holder
from app.config.feature_flags import FeatureFlag
from app.config.settings import settings
from app.constants.browser import BrowserEngine, JobEnding
from app.constants.cache import SUBSCRIPTION_PLAN_CACHE_PREFIX, SUBSCRIPTION_PLAN_CACHE_TTL
from app.constants.llm import LLMProviderName
from app.db import postgresql as postgresql_module
from app.db.mongodb import collections
from app.db.mongodb.mongodb import MongoDB
from app.db.redis import AsyncRedisCommands, redis_cache
from app.db.repositories.subscriptions import subscription_repository
from app.models.conversation_send_models import ActiveBotConversation, BotMessageAccepted
from app.models.payment_models import PlanType, SubscriptionDocument
from app.models.vault_db_models import VaultItemKind
from app.schemas.browser import BrowserResultSnapshot
from app.schemas.dev_schemas import SeedDevDataRequest
from app.schemas.vault import CreateVaultItemRequest
from app.services.browser.handoff import get_handoff, get_pending_handoff_for_reply
from app.services.browser.job_events import JOB_TERMINAL_FRAME, read_job_events
from app.services.browser.jobs import done_state, get_latest_job
from app.services.dev_service import mint_dev_user, seed_dev_data
from app.services.feature_flags import set_user_flag
from app.services.vault.consent import record_consents
from app.services.vault.items import create_item
from app.utils.redis_utils import RedisPoolManager
from app.workers.tasks.conversation_sweep_tasks import conversation_sweep_cron
from shared.py.conversation_wire import ReplyOutcome
from tests.helpers import (
    TEST_CREDENTIAL_KEY,
    pick_free_port,
    worker_mongo_db_name,
    worker_redis_url,
)
from tests.integration.real.browser._stack.fake_models import FakeModels
from tests.integration.real.browser._stack.fixture_site import FixtureSite
from tests.integration.real.browser._stack.live_viewer import LiveViewer
from tests.integration.real.browser._stack.observe import OutboundObserver
from tests.integration.real.browser._stack.processes import (
    BrowserHost,
    BrowserWorker,
    StackProcess,
    api_process,
    browser_host,
    child_environment,
    proxy_process,
)
from tests.integration.real.browser._stack.progress import Progress
from tests.integration.real.browser._stack.tls import FixtureTls, issue
from tests.integration.real.browser._stack.transcript import Transcript

_TELEGRAM = "telegram"
_BOT_KEY = "browser-stack-bot-key-" + "x" * 16
_BOT_SESSION_SECRET = "browser-stack-session-" + "y" * 42  # pragma: allowlist secret
_FAKE_MODEL = "browser-stack-model"
_FAKE_KEY = "browser-stack-model-key"  # pragma: allowlist secret
_POLL_SECONDS = 0.2
#: Where the web live view dials a live link's code: liveSocketUrl in apps/web's browserApi.ts.
_LIVE_SOCKET_PATH = "/api/v1/browser/live/"
#: The key a stack claims its Redis database by, and how long a claim lives unrefreshed.
_CLAIM_KEY = "browser-stack:owner"
_CLAIM_SECONDS = 60
#: How long a whole browser run may take in this stack before a scenario gives up on it.
RUN_SECONDS = 120.0
#: One scenario's cap, the stack's boot included for a module's first: the boot's own
#: deadlines (READY_SECONDS) plus a scenario's two longest waits, with room to say why.
SCENARIO_SECONDS = 480


def required_binary(variable: str, fallback: str | None = None) -> str:
    """Return the browser binary a host needs; a missing one fails the stack, never skips it."""
    found = os.environ.get(variable) or (shutil.which(fallback) if fallback else None)
    if not found:
        pytest.fail(f"the browser stack needs {variable} (the engine binary a host launches)")
    return found


@dataclass(frozen=True)
class BotUser:
    """A GAIA user linked to a Telegram account, as the bot addresses them."""

    user_id: str
    telegram_id: str


@dataclass(frozen=True)
class BotReply:
    """What one posted message was answered with: its text, and the conversation it ran in."""

    text: str
    conversation_id: str | None
    error: str | None


class BrowserStack:
    """The whole browser path, wired together and observable."""

    def __init__(self, log_dir: Path, progress: Progress) -> None:
        self.log_dir = log_dir
        self.progress = progress
        self.site = FixtureSite()
        self.models = FakeModels()
        self.redis_url = worker_redis_url(settings.REDIS_URL or "redis://localhost:6379/0")
        # Each worker's own, like its Redis: a stack's sweeper reads every conversation in
        # the database, and another stack's live work has no lock in this one's Redis.
        self.mongo_db_name = worker_mongo_db_name()
        self.api_port = pick_free_port()
        self.proxy_port = pick_free_port()
        #: One key for both hosts: the worker presents the same BROWSER_HOST_KEY to each.
        self.host_key = secrets.token_hex(16)
        #: Encrypts the logins a run saves, as production's key does.
        self.state_key = Fernet.generate_key().decode()
        self.observer = OutboundObserver(
            settings.RABBITMQ_URL, progress, self.api_url, self._bot_headers
        )
        self.tls: FixtureTls | None = None
        self.chrome: BrowserHost | None = None
        self.obscura: BrowserHost | None = None
        self.worker: BrowserWorker | None = None
        self.api: StackProcess | None = None
        self.proxy: StackProcess | None = None
        self.redis: Redis | None = None
        self.mongo: MongoDB | None = None
        self.pg: AsyncEngine | None = None
        self.arq: ArqRedis | None = None
        self._patches: pytest.MonkeyPatch = pytest.MonkeyPatch()
        self._claim: asyncio.Task[None] | None = None

    @property
    def api_url(self) -> str:
        return f"http://127.0.0.1:{self.api_port}"

    @property
    def public_url(self) -> str:
        """The single origin a user reaches, through the self-host proxy."""
        return f"http://127.0.0.1:{self.proxy_port}"

    # --- lifecycle ----------------------------------------------------------

    async def start(self) -> None:
        say = self.progress.say
        say(
            f"booting on Redis {self.redis_url}, Mongo {self.mongo_db_name}, RabbitMQ {_without_credentials(settings.RABBITMQ_URL)}"
        )
        await self._own_the_redis_database()
        tls = self.tls = issue(self.log_dir)
        await self.site.start(tls)
        await self.models.start()
        say(f"fixture site at {self.site.a} and {self.site.b}, models at {self.models.base_url}")
        self.chrome = browser_host(
            BrowserEngine.CHROMIUM,
            required_binary("CHROMIUM_BIN", "google-chrome"),
            self.host_key,
            (self.site.origins, tls.ca_file),
            self.log_dir,
        )
        self.obscura = browser_host(
            BrowserEngine.OBSCURA,
            required_binary("OBSCURA_BIN"),
            self.host_key,
            (self.site.origins, tls.ca_file),
            self.log_dir,
        )
        env = child_environment(self._app_environment())
        if self.redis is None:
            raise RuntimeError("the stack claims its Redis database before it starts the worker")
        self.worker = BrowserWorker(env, self.log_dir, self.redis)
        self.api = api_process(env, self.api_port, self.log_dir)
        self.proxy = proxy_process(
            required_binary("CADDY_BIN", "caddy"), self.proxy_port, self.api_port, self.log_dir
        )
        for process in (self.chrome.process, self.obscura.process, self.api, self.proxy):
            process.start()
        say(f"processes started; logs in {self.log_dir}")
        await asyncio.gather(
            self._phase("Chrome host answers healthz", self.chrome.wait_ready()),
            self._phase("Obscura host answers healthz", self.obscura.wait_ready()),
            self._phase("browser worker serves its queue", self.worker.start()),
            self._phase("API serves", self.api.wait_healthy(f"{self.api_url}/health")),
            self._phase(
                "proxy reaches the API", self.proxy.wait_healthy(f"{self.public_url}/api/v1/ping")
            ),
        )
        await self._lend_the_app_this_loops_clients()
        await self.observer.start()
        say("ready")

    async def _phase(self, what: str, waiting: Awaitable[None]) -> None:
        await waiting
        self.progress.say(what)

    async def _own_the_redis_database(self) -> None:
        """Claim this stack's Redis database, then empty it: its ARQ queue and job keys are this stack's alone.

        Two stacks on one database steal each other's browser jobs, so a held claim
        fails the boot naming its holder rather than letting the scenarios race.
        """
        self.redis = Redis.from_url(self.redis_url, decode_responses=True)
        holder = f"{socket.gethostname()}:{os.getpid()}"
        if not await self.redis.set(_CLAIM_KEY, holder, nx=True, ex=_CLAIM_SECONDS):
            raise RuntimeError(
                f"Redis {self.redis_url} is already a browser stack's (held by "
                f"{await self.redis.get(_CLAIM_KEY)}); give this run its own database "
                "(REDIS_URL / GAIA_REDIS_DB_BASE)"
            )
        await self.redis.flushdb()
        await self.redis.set(_CLAIM_KEY, holder, ex=_CLAIM_SECONDS)
        self._claim = asyncio.create_task(self._keep_claim(holder))

    async def _keep_claim(self, holder: str) -> None:
        redis = self.redis
        if redis is None:
            raise RuntimeError("the claim is kept only after it is made")
        while True:
            await asyncio.sleep(_CLAIM_SECONDS / 3)
            await redis.set(_CLAIM_KEY, holder, ex=_CLAIM_SECONDS)

    async def stop(self) -> None:
        await self.observer.stop()
        processes = (
            self.proxy,
            self.api,
            self.worker.process if self.worker else None,
            self.chrome.process if self.chrome else None,
            self.obscura.process if self.obscura else None,
        )
        for process in processes:
            if process is not None:
                process.stop()
        await self.models.stop()
        await self.site.stop()
        if self._claim is not None:
            self._claim.cancel()
            await asyncio.gather(self._claim, return_exceptions=True)
        self._patches.undo()
        if self.mongo is not None:
            self.mongo.client.close()
        if self.pg is not None:
            await self.pg.dispose()
        if self.arq is not None:
            await self.arq.aclose()
        if self.redis is not None:
            await self.redis.flushdb()
            await self.redis.aclose()
        self.progress.say("stopped")

    def logs(self) -> str:
        """Every process's log tail, for a failing scenario's report."""
        processes = [
            self.proxy,
            self.api,
            self.worker.process if self.worker else None,
            self.chrome.process if self.chrome else None,
            self.obscura.process if self.obscura else None,
        ]
        return "\n".join(p.tail() for p in processes if p is not None)

    def _app_environment(self) -> dict[str, str]:
        """Return what the API and the worker need beyond the test process's own environment."""
        if self.chrome is None or self.obscura is None:
            raise RuntimeError("the hosts are built before the app processes")
        return {
            "ENV": "development",
            "REDIS_URL": self.redis_url,
            "MONGO_DB_NAME": self.mongo_db_name,
            "RABBITMQ_URL": settings.RABBITMQ_URL,
            "DEV_DEFAULT_MODEL": LLMProviderName.CUSTOM.value,
            "DEV_LLM_BASE_URL": self.models.base_url,
            "DEV_LLM_API_KEY": _FAKE_KEY,
            "DEV_LLM_MODEL": _FAKE_MODEL,
            "DEV_LLM_API": "chat_completions",
            "OPENROUTER_BASE_URL": self.models.base_url,
            "OPENROUTER_API_KEY": _FAKE_KEY,
            "BROWSER_JEV_PROVIDER": "openrouter",
            "GOOGLE_GEMINI_BASE_URL": self.models.gemini_base_url,
            "BROWSER_HOST_URL": self.obscura.url,
            "BROWSER_HOST_KEY": self.host_key,
            "BROWSER_FALLBACK_HOST_URL": self.chrome.url,
            "HOST": self.public_url,
            "GAIA_BOT_API_KEY": _BOT_KEY,
            "BOT_SESSION_TOKEN_SECRET": _BOT_SESSION_SECRET,
            "BROWSER_STATE_ENCRYPTION_KEY": self.state_key,
            # The env KEK this process seals vault items under, so the worker opens them.
            "CREDENTIAL_ENCRYPTION_KEY": TEST_CREDENTIAL_KEY,
            "VAULT_KMS_KEY_ARN": "",
        }

    async def _lend_the_app_this_loops_clients(self) -> None:
        """Point the app helpers this process calls (users, job state, handoffs, the plan cache, the job queue) at the stack's own clients.

        The app's Mongo and Redis clients are module globals that bind to the first
        event loop using them; a stack lives on its own loop and closes its clients
        in stop(), so a second stack in this process never reaches a closed loop.
        """
        if self.redis is None:
            raise RuntimeError("the stack's Redis client is made when it claims its database")
        self.mongo = MongoDB(uri=settings.MONGO_DB, db_name=self.mongo_db_name)
        self._patches.setattr(collections, "_get_collection", self.mongo.get_collection)
        self._patches.setattr(redis_cache, "redis", cast(AsyncRedisCommands, self.redis))
        self.arq = await create_pool(RedisSettings.from_dsn(self.redis_url))
        self._patches.setattr(RedisPoolManager, "_pool", self.arq)
        self._patches.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", TEST_CREDENTIAL_KEY)
        self._patches.setattr(settings, "VAULT_KMS_KEY_ARN", None)
        url, connect_args = postgresql_module._adapt_url_for_asyncpg(settings.POSTGRES_URL)
        self.pg = create_async_engine(url, poolclass=NullPool, connect_args=connect_args)
        async with self.pg.begin() as conn:
            await postgresql_module.bootstrap_schema(conn)
        engine = self.pg

        async def _engine() -> AsyncEngine:
            return engine

        self._patches.setattr(postgresql_module, "get_postgresql_engine", _engine)

    # --- users and chats ------------------------------------------------------

    async def new_user(self) -> BotUser:
        """Mint a user through the real signup path, link a Telegram account, and make them PRO."""
        email = f"browser-stack-{uuid.uuid4().hex[:10]}@gaia.test"
        user = await mint_dev_user(email)
        seeded = await seed_dev_data(SeedDevDataRequest(email=email, platform_links=[_TELEGRAM]))
        await _make_pro(user.id)
        return BotUser(user_id=user.id, telegram_id=seeded.platform_user_ids[_TELEGRAM])

    async def watch(self, destination_id: str) -> Transcript:
        return await self.observer.watch(destination_id)

    async def say(self, user: BotUser, text: str, *, channel_id: str | None = None) -> BotReply:
        """Send one message as the Telegram bot would, and read the turn's reply."""
        body = {
            "message": text,
            "platform": _TELEGRAM,
            "platform_user_id": user.telegram_id,
            "channel_id": channel_id,
            "is_dm": channel_id is None,
        }
        # The events stream sends a keepalive, so a reply that never comes is bounded as a whole.
        async with (
            asyncio.timeout(RUN_SECONDS),
            httpx.AsyncClient(
                base_url=self.api_url,
                headers=self._bot_headers(user.telegram_id),
                timeout=RUN_SECONDS,
            ) as client,
        ):
            posted = await client.post("/api/v1/bot/messages", json=body)
            if posted.status_code != 202:
                raise AssertionError(f"bot/messages answered {posted.status_code}: {posted.text}")
            accepted = BotMessageAccepted.model_validate(posted.json())
            # The bot follows the conversation for the chat from the server's cursor, as it does on every post.
            self.observer.follow(
                ActiveBotConversation(
                    conversation_id=accepted.conversation_id,
                    platform_user_id=user.telegram_id,
                    channel_id=channel_id,
                    is_dm=channel_id is None,
                    after_seq=accepted.after_seq,
                    partial_reply=accepted.partial_reply,
                ),
                expect=accepted.seq,
            )
            reader = TurnReader(text, accepted.message_id, wait_for_work=False)
            await follow(
                client, self.api_url, accepted.conversation_id, reader, after=accepted.seq - 1
            )
        turn = reader.turn()
        return BotReply(
            text=turn.reply,
            conversation_id=accepted.conversation_id,
            error="reply_failed" if turn.outcome is ReplyOutcome.FAILED else None,
        )

    async def stop_command(self, user: BotUser, *, channel_id: str | None = None) -> None:
        """Send /stop the way the bot does: stop that chat's conversation, keeping its session."""
        async with httpx.AsyncClient(base_url=self.api_url, timeout=30) as client:
            response = await client.post(
                "/api/v1/bot/stop",
                json={
                    "platform": _TELEGRAM,
                    "platform_user_id": user.telegram_id,
                    "channel_id": channel_id,
                    "is_dm": channel_id is None,
                },
                headers=self._bot_headers(user.telegram_id),
            )
            if response.status_code != 200:
                raise AssertionError(f"bot/stop answered {response.status_code}: {response.text}")

    def _bot_headers(self, telegram_id: str) -> dict[str, str]:
        return {
            "X-Bot-API-Key": _BOT_KEY,
            "X-Bot-Platform": _TELEGRAM,
            "X-Bot-Platform-User-Id": telegram_id,
        }

    async def set_obscura(self, user: BotUser) -> None:
        """Opt the user into the fast engine through the settings toggle's own path."""
        await set_user_flag(user.user_id, FeatureFlag.BROWSER_OBSCURA.value, True)

    async def save_login(self, user: BotUser, site: str, password: str) -> str:
        """Save a login in the user's vault, approved on site as after their first yes; return its id."""
        item = await create_item(
            user.user_id,
            CreateVaultItemRequest(
                name=f"login-{uuid.uuid4().hex[:8]}",
                kind=VaultItemKind.LOGIN,
                hosts=[site],
                secret=SecretStr(password),
            ),
        )
        uses = {"secrets": {"login": {"item": item.id, "site": site}}}
        await record_consents(user.user_id, "browser_task", uses, f"stack-{item.id}")
        return item.id

    async def set_jev(self, user: BotUser) -> None:
        """Opt the user into Jev through the settings toggle's own path; off, the agent runs alone."""
        await set_user_flag(user.user_id, FeatureFlag.BROWSER_JEV.value, True)

    # --- the run --------------------------------------------------------------

    async def job_for(self, conversation_id: str, *, timeout: float = 30.0) -> str:
        """Return the job a conversation's turn started, once it is recorded."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job_id = await get_latest_job(conversation_id)
            if job_id is not None:
                return job_id
            await asyncio.sleep(_POLL_SECONDS)
        raise AssertionError(f"no browser job started in {conversation_id} within {timeout}s")

    async def finished(self, job_id: str, *, timeout: float = RUN_SECONDS) -> BrowserResultSnapshot:
        """Wait for a job to end, its feed closed, and return the result card it ended on."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            frames = await _feed(job_id)
            if await done_state(job_id) is not None and JOB_TERMINAL_FRAME in frames:
                results = [
                    card
                    for frame in frames
                    for card in _cards_in(frame)
                    if card.get("kind") == "result"
                ]
                return BrowserResultSnapshot.model_validate(results[-1])
            if self.worker is not None:
                self.worker.process.assert_alive()
            await asyncio.sleep(_POLL_SECONDS)
        raise AssertionError(f"job {job_id} did not end within {timeout}s\n{self.logs()}")

    async def settled(self, conversation_id: str, *, timeout: float = RUN_SECONDS) -> None:
        """Wait until nothing more can be said in a conversation: no executor run, no job running, no message in flight.

        Holds twice in a row, a poll apart, so a run that a delivery just woke is seen.
        """
        deadline = time.monotonic() + timeout
        quiet = 0
        while time.monotonic() < deadline:
            job_id = await get_latest_job(conversation_id)
            running = job_id is not None and await done_state(job_id) is None
            idle = not running and await get_lock_holder(conversation_id) is None
            quiet = quiet + 1 if idle and await self.observer.drained(conversation_id) else 0
            if quiet >= 2:
                return
            await asyncio.sleep(1.0)
        raise AssertionError(f"{conversation_id} never went quiet within {timeout}s\n{self.logs()}")

    async def swept_since(self, since_ms: int) -> bool:
        """Whether a conversation sweep due after since_ms (epoch milliseconds) has finished without failing."""
        prefix = f"{result_key_prefix}{conversation_sweep_cron().name}:"
        # ARQ pickles its results, which the stack's decoding client cannot read.
        async with Redis.from_url(self.redis_url) as raw:
            for key in await raw.keys(f"{prefix}*"):
                due = int(key.decode().removeprefix(prefix))
                result = await raw.get(key)
                if due > since_ms and result is not None and deserialize_result(result).success:
                    return True
        return False

    async def handoff_waiting(self, user: BotUser) -> bool:
        """Whether a bot run of this user is waiting on the user right now."""
        handoff_id = await get_pending_handoff_for_reply(f"{_TELEGRAM}:{user.user_id}")
        return handoff_id is not None and await get_handoff(handoff_id) is not None

    async def pending_handoff(self, user: BotUser, *, timeout: float = RUN_SECONDS) -> str:
        """Return the handoff a bot run of this user is waiting on, once it is raised."""
        address = f"{_TELEGRAM}:{user.user_id}"
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            handoff_id = await get_pending_handoff_for_reply(address)
            if handoff_id is not None and await get_handoff(handoff_id) is not None:
                return handoff_id
            await asyncio.sleep(_POLL_SECONDS)
        raise AssertionError(f"no handoff was raised within {timeout}s\n{self.logs()}")

    async def ending(self, job_id: str) -> JobEnding | None:
        """Return how the job's ending was recorded: stopped or finished, None while it runs."""
        ended = await done_state(job_id)
        return ended.ending if ended is not None else None

    async def sessions_of(self, job_id: str) -> list[str]:
        """Return every browser session the run opened, in order: one, or two after a move to Chrome."""
        sessions = [
            str(card["session_id"])
            for frame in await _feed(job_id)
            for card in _cards_in(frame)
            if card.get("kind") == "session"
        ]
        return list(dict.fromkeys(sessions))

    def live_view(self, live_url: str) -> AbstractAsyncContextManager[LiveViewer]:
        """Open the live view a live link leads to, as its web page dials it: through the proxy."""
        code = urlsplit(live_url).path.rstrip("/").rsplit("/", 1)[-1]
        return LiveViewer.open(f"ws://127.0.0.1:{self.proxy_port}{_LIVE_SOCKET_PATH}{code}")

    def kill_obscura_engine(self) -> None:
        """SIGKILL the Obscura engine under its host, as an engine crash would end it."""
        if self.obscura is None or self.obscura.process.proc is None:
            raise RuntimeError("the Obscura host is not running")
        engines = [
            child
            for child in psutil.Process(self.obscura.process.proc.pid).children(recursive=True)
            if "obscura" in child.name()
        ]
        if not engines:
            raise AssertionError("the Obscura host runs no engine to kill")
        for engine in engines:
            engine.kill()

    async def decide_on_live_page(self, live_url: str, decision: str) -> int:
        """Press the live view page's Done ("continue") or Cancel, as its buttons do.

        The link opens the web app's page; its buttons answer through the proxy, on {code}/decision.
        """
        code = urlsplit(live_url).path.rstrip("/").rsplit("/", 1)[-1]
        async with httpx.AsyncClient(base_url=self.public_url, timeout=30) as client:
            response = await client.post(
                f"{_LIVE_SOCKET_PATH}{code}/decision", json={"decision": decision}
            )
        return response.status_code


async def _feed(job_id: str) -> list[dict[str, object]]:
    """Return every frame the job's feed holds now, its closing frame included."""
    return [payload for _, payload in await read_job_events(job_id, "0-0")]


def _without_credentials(url: str) -> str:
    parts = urlsplit(url)
    host = f"{parts.hostname or ''}{f':{parts.port}' if parts.port else ''}"
    return parts._replace(netloc=host).geturl()


def _cards_in(frame: Any) -> list[dict[str, Any]]:
    """Return every card a feed frame carries, however deep its envelope nests it."""
    if not isinstance(frame, dict):
        return []
    found = [frame] if "kind" in frame else []
    for value in frame.values():
        found.extend(_cards_in(value))
    return found


async def _make_pro(user_id: str) -> None:
    """Both halves of PRO state the paid gate reads: the subscription row and the plan cache."""
    now = datetime.now(UTC)
    await subscription_repository.create(
        SubscriptionDocument(
            dodo_subscription_id=f"sub_browser_stack_{ObjectId()}",
            user_id=user_id,
            status="active",
            created_at=now,
            updated_at=now,
        )
    )
    await redis_cache.set(
        f"{SUBSCRIPTION_PLAN_CACHE_PREFIX}{user_id}",
        {"plan_type": PlanType.PRO.value},
        ttl=SUBSCRIPTION_PLAN_CACHE_TTL,
    )
