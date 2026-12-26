"""One whole browser stack, and the handles a scenario drives it by.

The API (where the executor drives the browser), two browser hosts (Chrome,
and Obscura) and the real Telegram bot pipeline (gaia-sim serve, bot.py) are
child processes; the models and the two-origin fixture site are local servers
in this process. A scenario talks to it the way a Telegram user does: each
message and /stop goes through the bot, and what the bot shows each chat is
read as transcripts. What a user opens (the live view, its Done and Cancel,
recaps) goes through the self-host Caddy in front of the API, so it works only
where a deployed proxy forwards it.

With real_models the API calls the models the environment names (DEV_LLM_* for
the OpenCode lane, the provider keys) instead of the fake ones: a scenario's
scripted executor turns are then never read.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
import contextlib
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
from typing import cast
from urllib.parse import urlsplit
import uuid

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from cryptography.fernet import Fernet
import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import NullPool

from app.agents.core.background.executor_queue import get_lock_holder
from app.config.settings import settings
from app.constants.browser import BrowserEngine
from app.constants.cache import SUBSCRIPTION_PLAN_CACHE_PREFIX, SUBSCRIPTION_PLAN_CACHE_TTL
from app.constants.llm import LLMProviderName
import app.db.postgresql as postgresql_module
from app.db.redis import AsyncRedisCommands, redis_cache
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.tables.conversations import ConversationEntryRow
from app.models.conversation_log_models import EntryKind
from app.models.hil_models import ApprovalLedgerDocument
from app.models.payment_models import PlanType, SubscriptionDocument, SubscriptionStatus
from app.schemas.dev_schemas import SeedDevDataRequest
from app.services.bot_service import BotService
from app.services.dev_service import mint_dev_user, seed_dev_data
from app.services.hil.preferences import update_hil_preferences
from app.utils.redis_utils import RedisPoolManager
from shared.py.ids import new_object_id
from tests._harness.waits import until
from tests._harness.worker_redis import worker_redis
from tests.helpers import (
    pick_free_port,
    present,
    recreate_migrated_database,
    worker_database_url,
    worker_rabbitmq_url,
    worker_redis_url,
)
from tests.integration.real.browser._stack.bot import SimBot
from tests.integration.real.browser._stack.fake_models import FakeModels
from tests.integration.real.browser._stack.fixture_site import (
    LOCAL_FIXTURE_HOST,
    PUBLIC_FIXTURE_HOST,
    FixtureSite,
)
from tests.integration.real.browser._stack.live_viewer import LiveViewer
from tests.integration.real.browser._stack.processes import (
    BrowserHost,
    StackProcess,
    api_process,
    browser_host,
    child_environment,
    proxy_process,
)
from tests.integration.real.browser._stack.progress import Progress
from tests.integration.real.browser._stack.sandbox import SANDBOX_ROOT_ENV, SANDBOX_VENV_ENV
from tests.integration.real.browser._stack.tls import FixtureTls, issue
from tests.integration.real.browser._stack.transcript import Transcript

_TELEGRAM = "telegram"
_BOT_KEY = "browser-stack-bot-key-" + "x" * 16
_BOT_SESSION_SECRET = "browser-stack-session-" + "y" * 42  # pragma: allowlist secret
_FAKE_MODEL = "browser-stack-model"
_FAKE_KEY = "browser-stack-model-key"  # pragma: allowlist secret
#: How long one quiet check waits on the bot: a run that takes the lock meanwhile is named at the next check.
_DRAIN_SLICE_SECONDS = 2.0
#: Where the web live view dials a live link's code: liveSocketUrl in apps/web's browserApi.ts.
_LIVE_SOCKET_PATH = "/api/v1/browser/live/"
#: The key a stack claims its Redis database by, and how long a claim lives unrefreshed.
CLAIM_KEY = "browser-stack:owner"
_CLAIM_SECONDS = 60
#: The stack this process runs: one at a time, so a new one ends one whose teardown a timeout cut short.
_RUNNING: list[BrowserStack] = []
#: Where mise eval:browser has the real-model run write its transcripts and index; unset, the run is driven.
BROWSER_EVAL_OUT = "BROWSER_EVAL_OUT"
#: How long a scripted browser run may take before a scenario gives up on it.
DRIVEN_RUN_SECONDS = 120.0
#: How long a real model's browser run may take: a 3-page form measured 78-112 s to its approval.
REAL_MODEL_RUN_SECONDS = 300.0
#: The window every wait of a scenario uses, for the models this run drives.
RUN_SECONDS = REAL_MODEL_RUN_SECONDS if os.environ.get(BROWSER_EVAL_OUT) else DRIVEN_RUN_SECONDS
#: The stack's boot deadlines (READY_SECONDS) with room to say why, in one scenario's cap.
_BOOT_SECONDS = 240
#: One scenario's cap, the stack's boot included for a module's first: the boot plus a
#: scenario's two longest waits.
SCENARIO_SECONDS = _BOOT_SECONDS + 2 * int(RUN_SECONDS)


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
    email: str


@dataclass(frozen=True)
class BotReply:
    """Where one message the user sent went: the conversation it runs in."""

    conversation_id: str


class BrowserStack:
    """The whole browser path, wired together and observable."""

    def __init__(
        self,
        log_dir: Path,
        progress: Progress,
        *,
        sandbox_venv: Path,
        real_models: bool = False,
        run_cap_seconds: int | None = None,
    ) -> None:
        self.log_dir = log_dir
        #: The venv holding the pinned browser-use every user's sandbox links in.
        self.sandbox_venv = sandbox_venv
        #: Where each user's sandbox home lives (sandbox.py).
        self.sandboxes = log_dir / "sandboxes"
        self.progress = progress
        self.real_models = real_models
        #: The API's BROWSER_RUN_CAP_SECONDS, shortened for a module that reaches the cap; None keeps it.
        self.run_cap_seconds = run_cap_seconds
        # A real model sees a site under a public name; driven runs never depend on outside DNS.
        self.site = FixtureSite(host=PUBLIC_FIXTURE_HOST if real_models else LOCAL_FIXTURE_HOST)
        self.models = FakeModels()
        self.redis_url = worker_redis_url()
        # Each xdist worker's own, like its Redis: another stack's live work has no lock
        # in this one's Redis.
        self.database_url = worker_database_url("browser")
        # And its own vhost: the bot is the one consumer of the outbound queue, as in production.
        self.rabbitmq_url = worker_rabbitmq_url(present(settings.RABBITMQ_URL))
        self.api_port = pick_free_port()
        self.proxy_port = pick_free_port()
        #: One key for both hosts: the API presents the same BROWSER_HOST_KEY to each.
        self.host_key = secrets.token_hex(16)
        #: Encrypts the logins a run saves, as production's key does.
        self.state_key = Fernet.generate_key().decode()
        # The bot reaches the API where a step photo's URL points: the public origin (HOST).
        self.bot = SimBot(
            api_url=self.public_url,
            frontend_url=self.public_url,
            bot_key=_BOT_KEY,
            rabbitmq_url=self.rabbitmq_url,
            log_dir=log_dir,
        )
        self.tls: FixtureTls | None = None
        self.chrome: BrowserHost | None = None
        self.obscura: BrowserHost | None = None
        self.api: StackProcess | None = None
        self.proxy: StackProcess | None = None
        self.redis: Redis | None = None
        self.engine: AsyncEngine | None = None
        self.arq: ArqRedis | None = None
        self._patches: pytest.MonkeyPatch = pytest.MonkeyPatch()
        self._owns_the_stores = False
        self._claim: asyncio.Task[None] | None = None
        self._stopping = asyncio.Event()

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
            f"booting on Redis {self.redis_url}, Postgres {urlsplit(self.database_url).path.lstrip('/')}, RabbitMQ {_without_credentials(self.rabbitmq_url)}"
        )
        await self._own_the_stores()
        tls = self.tls = issue(self.log_dir, self.site.host)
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
            self._phase("API serves", self.api.wait_healthy(f"{self.api_url}/health")),
            self._phase(
                "proxy reaches the API", self.proxy.wait_healthy(f"{self.public_url}/api/v1/ping")
            ),
        )
        await self._lend_the_app_this_loops_clients()
        await self._phase("the bot serves", self.bot.start())
        say("ready")

    async def _phase(self, what: str, waiting: Awaitable[None]) -> None:
        await waiting
        self.progress.say(what)

    async def _own_the_stores(self) -> None:
        """Claim this stack's Redis database, then empty it and its Postgres database: what is in them is this stack's alone.

        Two stacks on one database steal each other's browser jobs, so another process's
        claim fails the boot naming its holder; one this process holds is a stack it
        abandoned, ended first. An earlier run's conversations left answering in Postgres
        would be resumed by the bot at boot, so the boot starts from an empty one.
        """
        for abandoned in _RUNNING:
            abandoned._end_abandoned()
        _RUNNING.clear()
        self.redis = worker_redis(self.redis_url)
        holder = f"{socket.gethostname()}:{os.getpid()}"
        if not await self.redis.set(CLAIM_KEY, holder, nx=True, ex=_CLAIM_SECONDS):
            held = await self.redis.get(CLAIM_KEY)
            if held != holder:
                raise RuntimeError(
                    f"Redis {self.redis_url} is already a browser stack's (held by "
                    f"{held}); give this run its own database (REDIS_URL / GAIA_REDIS_DB_BASE)"
                )
        await self.redis.flushdb()
        await self.redis.set(CLAIM_KEY, holder, ex=_CLAIM_SECONDS)
        self._claim = asyncio.create_task(self._keep_claim(holder))
        self._owns_the_stores = True
        _RUNNING.append(self)
        await recreate_migrated_database(self.database_url)

    async def _keep_claim(self, holder: str) -> None:
        redis = self.redis
        if redis is None:
            raise RuntimeError("the claim is kept only after it is made")
        while not self._stopping.is_set():
            await redis.set(CLAIM_KEY, holder, ex=_CLAIM_SECONDS)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), _CLAIM_SECONDS / 3)

    def _end_abandoned(self) -> None:
        """Kill what a stack whose teardown never finished left serving: its API still takes this Redis's jobs."""
        for process in (
            self.bot.process,
            self.proxy,
            self.api,
            self.chrome.process if self.chrome else None,
            self.obscura.process if self.obscura else None,
        ):
            if process is not None:
                process.kill()
        if self._claim is not None and not self._claim.get_loop().is_closed():
            self._claim.cancel()
        self._claim = None
        self._owns_the_stores = False
        self._patches.undo()

    async def stop(self) -> None:
        await self.bot.stop()
        processes = (
            self.proxy,
            self.api,
            self.chrome.process if self.chrome else None,
            self.obscura.process if self.obscura else None,
        )
        for process in processes:
            if process is not None:
                process.stop()
        await self._end_sandbox_runners()
        await self.models.stop()
        await self.site.stop()
        if self._claim is not None:
            self._stopping.set()
            await asyncio.gather(self._claim, return_exceptions=True)
        self._patches.undo()
        if self.engine is not None:
            await self.engine.dispose()
        if self.arq is not None:
            await self.arq.aclose()
        if self.redis is not None:
            # A stack refused the claim, or taken over while stopping, empties nothing.
            if self._owns_the_stores:
                self._owns_the_stores = False
                await self.redis.flushdb()
            await self.redis.aclose()
        if self in _RUNNING:
            _RUNNING.remove(self)
        self.progress.say("stopped")

    async def _end_sandbox_runners(self) -> None:
        """End the browser runners and daemons the users' sandboxes still run: all run from under sandboxes."""
        ended = await asyncio.create_subprocess_exec("pkill", "-f", str(self.sandboxes))
        await ended.wait()

    async def restart_api(self) -> None:
        """Kill the API as a crashed machine would and serve again: what it held in memory is gone."""
        if self.api is None:
            raise RuntimeError("the API is started with the stack")
        self.api.kill()
        self.api.start()
        await self.api.wait_healthy(f"{self.api_url}/health")

    def logs(self) -> str:
        """Every process's log tail, for a failing scenario's report."""
        processes = [
            self.proxy,
            self.api,
            self.chrome.process if self.chrome else None,
            self.obscura.process if self.obscura else None,
        ]
        return "\n".join([*(p.tail() for p in processes if p is not None), self.bot.tail()])

    def _app_environment(self) -> dict[str, str]:
        """Return what the API needs beyond the test process's own environment."""
        if self.chrome is None or self.obscura is None:
            raise RuntimeError("the hosts are built before the app processes")
        return {
            "ENV": "development",
            "REDIS_URL": self.redis_url,
            "POSTGRES_URL": self.database_url,
            "RABBITMQ_URL": self.rabbitmq_url,
            **({} if self.real_models else self._fake_model_environment()),
            "BROWSER_HOST_URL": self.obscura.url,
            "BROWSER_HOST_KEY": self.host_key,
            "BROWSER_CHROME_HOST_URL": self.chrome.url,
            "HOST": self.public_url,
            "GAIA_BOT_API_KEY": _BOT_KEY,
            "BOT_SESSION_TOKEN_SECRET": _BOT_SESSION_SECRET,
            "BROWSER_STATE_ENCRYPTION_KEY": self.state_key,
            SANDBOX_ROOT_ENV: str(self.sandboxes),
            SANDBOX_VENV_ENV: str(self.sandbox_venv),
            **(
                {}
                if self.run_cap_seconds is None
                else {"BROWSER_RUN_CAP_SECONDS": str(self.run_cap_seconds)}
            ),
        }

    def _fake_model_environment(self) -> dict[str, str]:
        """Point every model the API calls (the dev lane, OpenRouter, Gemini's embeddings) at the fake models."""
        return {
            "DEV_DEFAULT_MODEL": LLMProviderName.CUSTOM.value,
            "DEV_LLM_BASE_URL": self.models.base_url,
            "DEV_LLM_API_KEY": _FAKE_KEY,
            "DEV_LLM_MODEL": _FAKE_MODEL,
            "DEV_LLM_API": "chat_completions",
            "OPENROUTER_BASE_URL": self.models.base_url,
            "OPENROUTER_API_KEY": _FAKE_KEY,
            "GOOGLE_GEMINI_BASE_URL": self.models.gemini_base_url,
        }

    async def _lend_the_app_this_loops_clients(self) -> None:
        """Point the app helpers this process calls (users, job state, handoffs, the plan cache, the job queue) at the stack's own clients.

        The app's Postgres engine and Redis client are module globals that bind to the first
        event loop using them; a stack lives on its own loop and closes its clients
        in stop(), so a second stack in this process never reaches a closed loop.
        """
        if self.redis is None:
            raise RuntimeError("the stack's clients are made when it claims its stores")
        engine = self.engine = postgresql_module.create_postgres_engine(
            self.database_url, poolclass=NullPool
        )

        async def stack_engine() -> AsyncEngine:
            return engine

        self._patches.setattr(postgresql_module, "get_postgresql_engine", stack_engine)
        self._patches.setattr(redis_cache, "redis", cast(AsyncRedisCommands, self.redis))
        self.arq = await create_pool(RedisSettings.from_dsn(self.redis_url))
        self._patches.setattr(RedisPoolManager, "_pool", self.arq)

    # --- users and chats ------------------------------------------------------

    async def new_user(self) -> BotUser:
        """Mint a user through the real signup path, link a Telegram account, and make them PRO."""
        email = f"browser-stack-{uuid.uuid4().hex[:10]}@gaia.test"
        user = await mint_dev_user(email)
        seeded = await seed_dev_data(SeedDevDataRequest(email=email, platform_links=[_TELEGRAM]))
        await _make_pro(user.id)
        return BotUser(
            user_id=user.id, telegram_id=seeded.platform_user_ids[_TELEGRAM], email=email
        )

    def watch(self, destination_id: str) -> Transcript:
        """Return what the bot shows the chat from now on; call before anything is sent there."""
        return self.bot.watch(destination_id)

    async def say(self, user: BotUser, text: str, *, channel_id: str | None = None) -> BotReply:
        """Send one message through the bot, as the user types it into Telegram; returns once it is posted."""
        await self.bot.send(user.telegram_id, text, channel_id)
        session_key = BotService.build_session_key(_TELEGRAM, user.telegram_id, channel_id)
        session = await bot_session_repository.get_by_session_key(session_key)
        if session is None:
            raise AssertionError(f"the bot posted {text!r} into no session ({session_key})")
        return BotReply(conversation_id=session.conversation_id)

    async def stop_command(self, user: BotUser, *, channel_id: str | None = None) -> None:
        """Send /stop through the bot, as the user does: it stops that chat's conversation."""
        await self.bot.send(user.telegram_id, "/stop", channel_id)

    async def ask_every_approval(self, user: BotUser) -> None:
        """Set the user's approvals to always ask, so a gated call waits on their word."""
        await update_hil_preferences(user.user_id, mode="always_ask")

    async def pending_approval(
        self,
        user: BotUser,
        tool_name: str,
        *,
        naming: str | None = None,
        timeout: float = RUN_SECONDS,
    ) -> str:
        """Return the id of the approval a tool call of the user's waits on, once it is asked.

        With naming, only an approval whose call carries that value: one the run asked before it
        read a value the user changed is not the one the user answers.
        """

        async def asked() -> str | None:
            for row in await approval_ledger_repository.list_pending_for_user(user.user_id):
                if row.tool_name == tool_name and (
                    naming is None or naming in json.dumps(row.args, default=str)
                ):
                    return row.approval_id
            return None

        approval = f"the {tool_name} approval" + (f" naming {naming!r}" if naming else "")
        approval_id = await until(asked, approval, within=timeout, every=0.2, seen=self.logs)
        assert approval_id is not None
        return approval_id

    async def approvals_asked(self, user: BotUser) -> list[ApprovalLedgerDocument]:
        """Every approval the user was asked, oldest first, whatever they answered."""
        return await approval_ledger_repository.list_for_user(user.user_id)

    # --- the run --------------------------------------------------------------

    async def settled(self, conversation_id: str, *, timeout: float = RUN_SECONDS) -> None:
        """Wait until nothing more can be said in a conversation: no executor run, no message in flight.

        Holds twice in a row, a poll apart, so a run that a delivery just woke is seen. Work
        comms dispatched counts as running until it finishes, even before its run takes the lock.
        """
        in_a_row = 0
        holding = "nothing checked yet"

        async def quiet_twice() -> bool:
            nonlocal in_a_row, holding
            holder = await get_lock_holder(conversation_id)
            open_work = await self._open_work(conversation_id)
            if holder is not None:
                holding = f"the busy lock, held by {holder}"
            elif open_work:
                holding = (
                    f"work started and never finished: {sorted(str(task) for task in open_work)}"
                )
            elif not await self.bot.drained(_DRAIN_SLICE_SECONDS):
                holding = "the bot, still answering or with deliveries queued"
            else:
                holding = ""
            in_a_row = 0 if holding else in_a_row + 1
            return in_a_row >= 2

        await until(
            quiet_twice,
            f"{conversation_id} going quiet",
            within=timeout,
            every=1.0,
            seen=lambda: f"{holding}\n{self.logs()}",
        )

    async def _open_work(self, conversation_id: str) -> set[str | None]:
        """Return the task ids of work the conversation log shows started and not finished; detached work (a subagent, a replay) logs no finish."""
        if self.engine is None:
            raise RuntimeError("the stack's Postgres engine is made when it starts")
        entry = ConversationEntryRow
        of_this_chat = entry.conversation_id == conversation_id
        async with self.engine.connect() as connection:
            started = await connection.scalars(
                select(entry.task_id).where(
                    of_this_chat,
                    entry.kind == EntryKind.WORK_STARTED.value,
                    entry.body["detached"].as_boolean().is_not(True),
                    # Work that joined a running task finishes with it.
                    entry.body["joins"].is_(None),
                )
            )
            finished = await connection.scalars(
                select(entry.task_id).where(
                    of_this_chat, entry.kind == EntryKind.WORK_FINISHED.value
                )
            )
            return set(started) - set(finished)

    def live_view(self, live_url: str) -> AbstractAsyncContextManager[LiveViewer]:
        """Open the live view a live link leads to, as its web page dials it: through the proxy."""
        code = urlsplit(live_url).path.rstrip("/").rsplit("/", 1)[-1]
        return LiveViewer.open(f"ws://127.0.0.1:{self.proxy_port}{_LIVE_SOCKET_PATH}{code}")

    async def reopen(self, live_url: str) -> int:
        """Press Reopen on a lapsed live link's page, as it posts it: through the proxy; return the status."""
        code = urlsplit(live_url).path.rstrip("/").rsplit("/", 1)[-1]
        async with httpx.AsyncClient() as page:
            answer = await page.post(f"{self.public_url}{_LIVE_SOCKET_PATH}{code}/reopen")
        return answer.status_code


def _without_credentials(url: str) -> str:
    parts = urlsplit(url)
    host = f"{parts.hostname or ''}{f':{parts.port}' if parts.port else ''}"
    return parts._replace(netloc=host).geturl()


async def _make_pro(user_id: str) -> None:
    """Both halves of PRO state the paid gate reads: the subscription row and the plan cache."""
    now = datetime.now(UTC)
    await subscription_repository.create(
        SubscriptionDocument(
            dodo_subscription_id=f"sub_browser_stack_{new_object_id()}",
            user_id=user_id,
            status=SubscriptionStatus.ACTIVE,
            created_at=now,
            updated_at=now,
        )
    )
    await redis_cache.set(
        f"{SUBSCRIPTION_PLAN_CACHE_PREFIX}{user_id}",
        {"plan_type": PlanType.PRO.value},
        ttl=SUBSCRIPTION_PLAN_CACHE_TTL,
    )
