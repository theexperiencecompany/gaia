"""The browser host: its engines, the live session registry, admission and leases.

One engine (Obscura or Chromium) takes new sessions. Each session is an isolated
browser context on its own CDP connection, with a host-owned page session on its
page for control work. A session lives on a lease its record's writes renew; one whose lease
runs out, whose connection drops or whose engine fails is gone from the registry
and says so to every caller. An engine grown past BROWSER_ENGINE_RECYCLE_MB is
replaced: a fresh one takes new sessions while the old one drains, and is
stopped when its last session ends.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from functools import partial
import secrets
from typing import Any
import uuid
from weakref import WeakValueDictionary

from playwright.sync_api import StorageState
from pydantic import SecretStr

from app.browser_host.cdp_mux import (
    CDP_CALL_TIMEOUT_SECONDS,
    CdpCommandError,
    CdpConnectionClosed,
    CdpFrame,
    CdpMux,
    CDPTimeoutError,
    cdp_call,
)
from app.browser_host.cdp_shapes import (
    CreatedContext,
    CreatedTarget,
    EventHead,
    TargetCreatedEvent,
    TargetInfo,
    TargetInfoReply,
    TargetList,
)
from app.browser_host.egress_proxy import EgressProxy, open_relays, relay_for
from app.browser_host.engine import (
    ChromiumBinary,
    Engine,
    launch_engine,
    proxy_bypass_list,
    resolve_chromium_binary,
)
from app.browser_host.gate_records import GateRecord, SecretDocument
from app.browser_host.live_page import LivePage
from app.browser_host.memory import memory_usage_mb
from app.browser_host.metrics import SessionMetrics
from app.browser_host.page_fit import PageFit
from app.browser_host.page_processes import session_page_processes
from app.browser_host.page_questions import PageQuestions
from app.browser_host.page_recovery import PageRecovery, crash_sink
from app.browser_host.sharp_windows import SharpWindows
from app.browser_host.sleeping import PageSleeper
from app.browser_host.storage import dump_storage_state, seed_storage_state
from app.browser_host.wire import BrowserHolder, HealthResponse, SessionInfo
from app.config.browser_host_settings import browser_host_settings
from app.constants.browser import (
    BROWSER_BLANK_URL,
    BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS,
    BROWSER_SESSION_LEASE_SECONDS,
    BrowserEngine,
    HostAdmissionRefusal,
    HostSessionEnd,
)
from app.constants.log_tags import LogTag
from shared.py.wide_events import log, spawn_logged_task

# The health probe backs a container healthcheck, so it gives up well inside the
# orchestrator's own timeout rather than share the generous call budget.
_CDP_HEALTH_TIMEOUT_SECONDS = 5.0
# Reserved for each in-flight and the next session, so a burst of concurrent
# creates cannot overshoot the watermark before their memory materializes.
_SESSION_COST_FLOOR_MB = 50
# How long a create waits for a session to end and free room before it is a 429.
_ADMISSION_WAIT_SECONDS = 5.0
# How long a page the user's own click opened gets to exist after Chrome says it is opening.
_OPENED_PAGE_ATTEMPTS = 40
_OPENED_PAGE_POLL_SECONDS = 0.05
# A context lives exactly as long as its session's connection: Chromium disposes
# it when that connection drops, so no failure path can leave one behind.
_TARGET_CREATED = "Target.targetCreated"
_CTX_OPTS: dict[str, Any] = {"disposeOnDetach": True}
# The host only counts requests in flight, so the page's process buffers no response for it.
# Muted videos start themselves and took 23% of ten agents' CPU; one started by a click plays.
# The script lives in a world of its own, which the page cannot see.
_NO_SELF_STARTING_VIDEO: dict[str, Any] = {
    "worldName": "media",
    "source": (
        "addEventListener('play', ({target}) => {"
        " if (target.muted && !navigator.userActivation.isActive) target.pause(); }, true)"
    ),
}
_KEEP_NO_BODIES: dict[str, Any] = {"maxTotalBufferSize": 0, "maxResourceBufferSize": 0}


@dataclass(frozen=True, slots=True)
class AgentPointer:
    """Where the agent last pointed, in page CSS pixels, and how many presses it has made so far."""

    x: float
    y: float
    clicks: int


@dataclass(frozen=True, slots=True)
class StepPhoto:
    """A step photo of the session's own page: it serves again until something happens there."""

    happened: tuple[float, float]
    jpeg: bytes


@dataclass(eq=False, slots=True)
class HostSession:
    """A single browser session: one isolated context, its page, and the connection carrying both."""

    session_id: str
    context_id: str
    target_id: str
    # The host's own session on the page: it carries the seeded init scripts,
    # which run only while the session that registered them stays attached.
    page_session: str
    # Obscura isolates every CDP connection, so everything driving the session rides this one.
    mux: CdpMux
    engine: Engine
    # The credential the CDP websocket URL carries (the user's sandbox), good for this session only.
    cdp_token: str
    # The live view's own credential: it takes the user's input, so the sandbox never holds it.
    live_token: str
    # The page in front: the last the agent, or the user holding the browser, brought there. The live view streams it.
    focused_target_id: str
    # The dialogs its pages wait on, and the host's own session on each page a user was shown.
    questions: PageQuestions
    # The pages that were in front before, oldest first: one that closes gives way to the one before it.
    fronted: list[str] = field(default_factory=list)
    # The page GAIA was on when it gave the browser to the user, back in front once it has it again.
    agents_page: str | None = None
    # Set (and replaced) whenever the focus moves, so every watcher wakes once per move.
    focus_moved: asyncio.Event = field(default_factory=asyncio.Event)
    # Where the agent last pointed; the live view draws it. Replaced, not mutated, so a viewer compares by value.
    pointer: AgentPointer | None = None
    # Set (and replaced) whenever the pointer moves, like focus_moved.
    pointer_moved: asyncio.Event = field(default_factory=asyncio.Event)
    lease: asyncio.TimerHandle | None = None
    connection_watch: asyncio.Task[None] | None = None
    # Stops the pages' processes while nobody uses them; None on Obscura, whose pages have none.
    sleeper: PageSleeper | None = None
    # The last step photo of the session's own page.
    photo: StepPhoto | None = None
    # Reopens the pages that crash; None on Obscura, which reports no crash.
    recovery: PageRecovery | None = None
    metrics: SessionMetrics = field(default_factory=SessionMetrics)
    # What the CDP gate stopped and the exact actions since permitted (proxy_gate.py).
    gate: GateRecord = field(default_factory=GateRecord)
    # Who holds the browser, and the size its page is shown at while the user does.
    fit: PageFit = field(init=False)
    # The screens its windows stand on; None on a build that has just the one.
    windows: SharpWindows | None = field(init=False)
    # The pages under a live view, each shared by the viewers streaming it.
    live_pages: WeakValueDictionary[str, LivePage] = field(default_factory=WeakValueDictionary)
    # The secrets GAIA typed here: masked out of every frame the sandbox reads (proxy.py).
    typed_secrets: set[str] = field(default_factory=set)
    # The documents it typed them into: page JavaScript there, reads included, is checked (proxy_gate.py).
    secret_documents: set[SecretDocument] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.windows = (
            SharpWindows(self.mux, self.engine.window_height) if self.engine.has_screens else None
        )
        self.fit = PageFit(self.mux, self.questions.watch, self.windows)

    def move_pointer(self, x: float, y: float, *, pressed: bool) -> None:
        """Record the agent's pointer at (x, y), counting a press, and wake every live view."""
        clicks = (self.pointer.clicks if self.pointer else 0) + int(pressed)
        self.pointer = AgentPointer(x=x, y=y, clicks=clicks)
        moved, self.pointer_moved = self.pointer_moved, asyncio.Event()
        moved.set()

    def watched(self) -> AbstractContextManager[None]:
        """Keep the page running while a person watches it live."""
        return nullcontext() if self.sleeper is None else self.sleeper.watched()

    def end_timers(self) -> None:
        """Cancel the lease and wake the pages for good, so they act on being closed."""
        self.cancel_lease()
        if self.sleeper is not None:
            self.sleeper.close()

    def cancel_lease(self) -> None:
        """Stop the lease from running out."""
        if self.lease is not None:
            self.lease.cancel()
            self.lease = None


class AtCapacityError(RuntimeError):
    """Raised when admission turns a session away: the session ceiling or the memory watermark."""

    def __init__(
        self,
        gate: HostAdmissionRefusal,
        *,
        used_mb: float,
        limit_mb: float,
        projected_mb: float,
        sessions: int,
        pending: int,
    ) -> None:
        super().__init__(f"at capacity ({gate})")
        self.gate = gate
        self.used_mb = used_mb
        self.limit_mb = limit_mb
        self.projected_mb = projected_mb
        self.sessions = sessions
        self.pending = pending


class SessionNotFoundError(KeyError):
    """Raised when a session id is not (or no longer) live on the host."""


class EngineUnresponsiveError(RuntimeError):
    """Raised when no engine serves, or it does not answer on its root connection in time."""


#: Starts an engine of a kind on a binary (None for Obscura) with a User-Agent and egress proxy URL,
#: returning it and the UA it learned.
LaunchEngine = Callable[
    [BrowserEngine, ChromiumBinary | None, str | None, str | None],
    Awaitable[tuple[Engine, str | None]],
]
#: Opens a connection to an engine's root websocket URL.
ConnectEngine = Callable[[str], CdpMux]
#: Reads (used_mb, limit_mb), what admission measures a new session against.
MemoryProbe = Callable[[], tuple[float, float]]


class BrowserHost:
    """Owns the engines and every live session on them, Obscura or Chromium alike (BROWSER_ENGINE)."""

    def __init__(
        self,
        on_fatal: Callable[[], None],
        *,
        launch: LaunchEngine = launch_engine,
        connect: ConnectEngine = CdpMux,
        memory: MemoryProbe = memory_usage_mb,
    ) -> None:
        # Called once when no engine can be brought back, so the process exits and is restarted.
        self._on_fatal = on_fatal
        self._launch_engine = launch
        self._connect = connect
        self._memory = memory
        self.failed = False
        self._chromium: ChromiumBinary | None = None
        # The relays sites are reached through, one per BROWSER_HOST_EGRESS_PROXY address: each user
        # keeps one, and the engines' own traffic takes the first.
        self._egress: list[EgressProxy] = []
        # Chromium's own User-Agent without the headless marker, learned on its first launch.
        self._user_agent: str | None = None
        self._engine: Engine | None = None
        # Replaced engines still serving sessions; each stops when its last one ends.
        self._retiring: set[Engine] = set()
        self._supervisors: dict[Engine, asyncio.Task[None]] = {}
        self._sessions: dict[str, HostSession] = {}
        # Creates admitted but not yet registered, overall and per engine.
        self._pending_slots = 0
        self._creating: Counter[Engine] = Counter()
        self._lock = asyncio.Lock()
        # Notified whenever a session or an admitted create goes away.
        self._slot_freed = asyncio.Condition(self._lock)
        # Serializes launching, replacing and stopping engines.
        self._engine_lock = asyncio.Lock()
        self._stopping = asyncio.Event()

    # --- lifecycle ---

    async def start(self) -> None:
        """Check the egress proxy answers, resolve the binary, launch the engine and supervise it."""
        if browser_host_settings.BROWSER_HOST_EGRESS_PROXY is not None:
            await self._start_egress(browser_host_settings.BROWSER_HOST_EGRESS_PROXY)
        if browser_host_settings.BROWSER_ENGINE is not BrowserEngine.OBSCURA:
            self._chromium = await asyncio.to_thread(resolve_chromium_binary)
        self._engine = await self._launch()
        log.info(f"{LogTag.BROWSER} browser host started")

    async def _start_egress(self, urls: SecretStr) -> None:
        self._egress = await open_relays(urls)
        log.info(
            f"{LogTag.BROWSER} browser host egress goes through a proxy",
            browser={
                "operation": "egress_check",
                "upstreams": [relay.upstream.address for relay in self._egress],
            },
        )

    async def stop(self) -> None:
        """Tear everything down: sessions' timers and watchers, then every engine."""
        self._stopping.set()
        for session in list(self._sessions.values()):
            session.end_timers()
            if session.connection_watch is not None:
                session.connection_watch.cancel()
        async with self._engine_lock:
            engines = [*self._retiring, *([self._engine] if self._engine is not None else [])]
            self._engine = None
            self._retiring.clear()
            for engine in engines:
                await self._stop_engine(engine)
        for relay in self._egress:
            relay.close()
        log.info(f"{LogTag.BROWSER} browser host stopped")

    @property
    def engine_up(self) -> bool:
        """Whether an engine is serving new sessions."""
        return self._engine is not None and self._engine.alive

    # --- session registry ---

    async def create_context(
        self, storage_state: StorageState | None, user_id: str | None = None
    ) -> HostSession:
        """Create an isolated context with one blank page, seeded with storage_state when given.

        user_id's sessions all reach sites from one address, when the host has several.

        Raises AtCapacityError once admission refuses, so the caller gets a clean
        429 instead of an engine that slowly runs out of memory.
        """
        await self._reserve_slot()
        engine = self._engine
        mux: CdpMux | None = None
        try:
            if engine is None or not engine.alive:
                raise EngineUnresponsiveError("no browser engine is serving")
            self._creating[engine] += 1
            try:
                mux = self._connect(engine.root_ws_url)
                await mux.start()
                session = await self._open_session(mux, engine, storage_state, user_id)
                async with self._lock:
                    # The reservation becomes the session in one critical section, so a
                    # concurrent create never sees it counted twice.
                    self._sessions[session.session_id] = session
                    self._pending_slots -= 1
            finally:
                # Only once the session is registered: the engine is never idle in between.
                self._creating[engine] -= 1
        except BaseException:
            async with self._lock:
                self._pending_slots -= 1
                self._slot_freed.notify_all()
            if mux is not None:
                await mux.close()
            raise
        self._arm_lease(session, BROWSER_SESSION_LEASE_SECONDS)
        await self.sample_resources(session.session_id)
        session.connection_watch = asyncio.create_task(self._watch_connection(session))
        if session.sleeper is not None:
            session.sleeper.start()
        log.set(browser={"session_id": session.session_id, "operation": "create"})
        log.info(f"{LogTag.BROWSER} browser context created")
        return session

    async def _open_session(
        self, mux: CdpMux, engine: Engine, storage_state: StorageState | None, user_id: str | None
    ) -> HostSession:
        options = _CTX_OPTS
        if user_id is not None and len(self._egress) > 1 and engine.kind is BrowserEngine.CHROMIUM:
            options = {
                **_CTX_OPTS,
                "proxyServer": relay_for(user_id, self._egress).url,
                "proxyBypassList": proxy_bypass_list(),
            }
        context_id = CreatedContext.model_validate(
            await cdp_call(mux, "Target.createBrowserContext", options)
        ).browser_context_id
        # Downloads are refused before the context can navigate, scoped to it alone.
        await cdp_call(
            mux, "Browser.setDownloadBehavior", {"behavior": "deny", "browserContextId": context_id}
        )
        target_id = CreatedTarget.model_validate(
            await cdp_call(
                mux,
                "Target.createTarget",
                {"url": BROWSER_BLANK_URL, "browserContextId": context_id},
            )
        ).target_id
        sleeper = (
            PageSleeper(mux, partial(session_page_processes, engine, context_id))
            if engine.kind is BrowserEngine.CHROMIUM
            else None
        )
        questions = PageQuestions(mux)
        page_session = await questions.watch(
            target_id, also=None if sleeper is None else sleeper.note_page_event
        )
        if storage_state:
            await seed_storage_state(mux, context_id, page_session, storage_state)
        if sleeper is not None:
            await cdp_call(
                mux,
                "Page.addScriptToEvaluateOnNewDocument",
                _NO_SELF_STARTING_VIDEO,
                session_id=page_session,
            )
            await cdp_call(mux, "Network.enable", _KEEP_NO_BODIES, session_id=page_session)
        session = HostSession(
            session_id=uuid.uuid4().hex,
            context_id=context_id,
            target_id=target_id,
            page_session=page_session,
            mux=mux,
            engine=engine,
            cdp_token=secrets.token_urlsafe(),
            live_token=secrets.token_urlsafe(),
            focused_target_id=target_id,
            questions=questions,
            sleeper=sleeper,
            recovery=PageRecovery(mux) if engine.kind is BrowserEngine.CHROMIUM else None,
            metrics=SessionMetrics(page_count=1),
        )
        if session.windows is not None:
            await session.windows.settle(target_id)
        await session.fit.hold_plain(target_id)
        mux.subscribe(partial(_hold_new_page, session))
        await cdp_call(mux, "Target.setDiscoverTargets", {"discover": True})
        return session

    async def dispose_context(self, session_id: str) -> StorageState:
        """Dump the context's storage_state, then dispose it. Returns the dump."""
        session = self.session(session_id)
        # The caller is releasing it now; an expiry must not dispose it under the dump.
        session.cancel_lease()
        await self.sample_resources(session_id)
        state: StorageState | None = None
        try:
            state = await self._dump(session)
            return state
        finally:
            # The context goes whether or not the dump answered: a hung dump used to
            # leave the session holding a slot after its caller had moved on.
            await self._end_session(session, HostSessionEnd.DISPOSED)
            if state is None:
                # The user's saved login went with it: not a clean disposal.
                log.error(
                    f"{LogTag.BROWSER} browser context disposed without saving its storage state",
                    error_type="StorageDumpFailed",
                )

    async def read_storage_state(self, session_id: str) -> StorageState:
        """Return the open context's storage_state now, leaving it open."""
        return await self._dump(self.session(session_id))

    def renew_lease(self, session_id: str, seconds: float) -> None:
        """Hold the session for seconds from now: the lifetime of the record it backs."""
        self._arm_lease(self.session(session_id), seconds)

    def note_cell(self, session_id: str, seconds: float) -> None:
        """Keep the pages running while the agent's code does, at most seconds from now; 0 once it ended."""
        sleeper = self.session(session_id).sleeper
        if sleeper is not None:
            sleeper.note_cell(seconds)

    def get(self, session_id: str) -> HostSession | None:
        """Return the live session, or None if unknown or gone."""
        return self._sessions.get(session_id)

    async def sample_resources(self, session_id: str) -> None:
        """Take one memory/CPU reading for a session (create, dispose)."""
        session = self._sessions.get(session_id)
        if session is None or session.engine.sampler is None:
            return
        reading = await asyncio.to_thread(session.engine.sampler.sample)
        if reading is not None:
            session.metrics.add_resource_sample(*reading)

    def note_navigation_started(self, session_id: str) -> None:
        """Record that a Page.navigate command left the client (called by the CDP proxy)."""
        session = self._sessions.get(session_id)
        if session is not None:
            session.metrics.start_navigation()

    def note_navigation_finished(self, session_id: str) -> None:
        """Record a load event coming back; closes the navigation's timing."""
        session = self._sessions.get(session_id)
        if session is not None:
            session.metrics.finish_navigation()

    def note_page_created(self, session_id: str) -> None:
        """Record that a Target.createTarget opened another page inside this session."""
        session = self._sessions.get(session_id)
        if session is not None:
            session.metrics.page_count += 1

    def note_focus(self, session_id: str, target_id: str) -> None:
        """Record the page brought to the front, waking every live view of it."""
        session = self._sessions.get(session_id)
        if session is None or session.focused_target_id == target_id:
            return
        session.fronted = [page for page in session.fronted if page != target_id]
        session.fronted.append(session.focused_target_id)
        session.focused_target_id = target_id
        moved, session.focus_moved = session.focus_moved, asyncio.Event()
        moved.set()

    async def pages(
        self, session: HostSession, *, timeout: float = CDP_CALL_TIMEOUT_SECONDS
    ) -> list[TargetInfo]:
        """Return the session's open pages."""
        targets = TargetList.model_validate(
            await cdp_call(session.mux, "Target.getTargets", timeout=timeout)
        )
        return [
            target
            for target in targets.target_infos
            if target.type == "page" and target.browser_context_id == session.context_id
        ]

    async def focused_target_id(self, session: HostSession) -> str | None:
        """Return the page to stream; None when none is open."""
        front = _in_front(session, await self.pages(session))
        return front.target_id if front is not None else None

    async def follow_opened(self, session: HostSession, opener: str, before: set[str]) -> None:
        """Bring to the front the page that opener just opened: one of its own that is not among those before."""
        for _ in range(_OPENED_PAGE_ATTEMPTS):
            for page in await self.pages(session):
                if page.opener_id == opener and page.target_id not in before:
                    self.note_focus(session.session_id, page.target_id)
                    return
            # A popup Chrome blocked never comes, and the user stays where they are.
            await asyncio.sleep(_OPENED_PAGE_POLL_SECONDS)

    async def give_browser(self, session: HostSession, holder: BrowserHolder) -> None:
        """Give the browser to the user, or back to GAIA with its own page in front."""
        if holder is BrowserHolder.USER:
            if not session.fit.user_holds:
                session.agents_page = session.focused_target_id
            await session.fit.give_to_user()
            return
        if session.fit.user_holds:
            # A page waiting on an answer can be neither resized nor driven.
            await session.questions.dismiss()
        await session.fit.give_to_agent()
        for page in list(session.live_pages.values()):
            await page.settle()
        if session.agents_page is not None:
            self.note_focus(session.session_id, session.agents_page)
            session.agents_page = None

    async def session_info(self, session_id: str) -> SessionInfo:
        """Build the GET /sessions/{id} view: liveness and the page url/title.

        Liveness is read on the engine's root connection, which no page's work can
        hold up; the page on the session's own, which a heavy page holds for seconds.
        """
        session = self.session(session_id)
        responsive, (url, title) = await asyncio.gather(
            session.engine.responsive(BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS),
            self._focused_page_meta(session),
        )
        if not responsive:
            raise EngineUnresponsiveError(session_id)
        return SessionInfo(
            session_id=session.session_id,
            live=session.engine.alive and not session.mux.closed,
            url=url,
            title=title,
        )

    async def healthz(self) -> HealthResponse:
        """Readiness for /healthz: a bounded CDP round-trip on the serving engine, not just liveness."""
        engine = self._engine
        responsive = engine is not None and await engine.responsive(_CDP_HEALTH_TIMEOUT_SECONDS)
        return HealthResponse(
            ok=responsive,
            sessions=len(self._sessions),
            engine_up=self.engine_up,
            cdp_responsive=responsive,
        )

    # --- internals ---

    def session(self, session_id: str) -> HostSession:
        """Return the live session; SessionNotFoundError if unknown or gone."""
        session = self._sessions.get(session_id)
        if session is None:
            raise SessionNotFoundError(session_id)
        return session

    async def _dump(self, session: HostSession) -> StorageState:
        if not session.engine.alive:
            # An empty state here is not the context's, and would be saved over the user's login.
            raise EngineUnresponsiveError(session.session_id)
        return await dump_storage_state(
            session.mux, session.context_id, (session.target_id, session.page_session)
        )

    def _arm_lease(self, session: HostSession, seconds: float) -> None:
        session.cancel_lease()
        session.lease = asyncio.get_running_loop().call_later(seconds, self._lease_expired, session)

    def _lease_expired(self, session: HostSession) -> None:
        session.lease = None
        spawn_logged_task(
            "browser_session_lease_expired",
            self._end_session(session, HostSessionEnd.LEASE_EXPIRED),
        )

    async def _watch_connection(self, session: HostSession) -> None:
        await session.mux.wait_closed()
        if self._sessions.get(session.session_id) is session and not self._stopping.is_set():
            spawn_logged_task(
                "browser_session_connection_lost",
                self._end_session(session, HostSessionEnd.CONNECTION_LOST),
            )

    async def _end_session(self, session: HostSession, how: HostSessionEnd) -> None:
        """Take a session off the registry and dispose its context, once, however it ended."""
        async with self._lock:
            if self._sessions.get(session.session_id) is not session:
                return
            del self._sessions[session.session_id]
            self._slot_freed.notify_all()
        session.end_timers()
        await self._close_session_connection(session)
        log.set(browser={"session_id": session.session_id, "operation": how.value})
        log.set_ns("browser", metrics=session.metrics.snapshot())
        log.info(f"{LogTag.BROWSER} browser session ended")
        await self._after_session_end(session.engine)

    async def _close_session_connection(self, session: HostSession) -> None:
        """Dispose the session's context and close its connection; a failed dispose is only logged.

        Closing the socket is what frees the session on a per-connection engine;
        disposing the context first keeps a shared-world engine tidy too.
        """
        if session.engine.alive and not session.mux.closed:
            try:
                await cdp_call(
                    session.mux,
                    "Target.disposeBrowserContext",
                    {"browserContextId": session.context_id},
                )
            except Exception as exc:  # the socket close below still frees it; teardown goes on
                log.warning(
                    f"{LogTag.BROWSER} browser host context dispose failed",
                    error_type=type(exc).__name__,
                )
        await session.mux.close()

    def _engine_idle(self, engine: Engine) -> bool:
        busy = any(s.engine is engine for s in self._sessions.values())
        return not busy and self._creating[engine] == 0

    async def _after_session_end(self, engine: Engine) -> None:
        """Stop a drained engine, or replace the serving one once it has outgrown its memory limit.

        Obscura keeps ~50 MB per disposed context, and an 11-hour engine took 57 s
        for a read a fresh one did in 0.8 s; each ended session is when it grows.
        """
        if self._stopping.is_set():
            return
        async with self._engine_lock:
            if engine in self._retiring:
                if self._engine_idle(engine):
                    self._retiring.discard(engine)
                    await self._stop_engine(engine)
                return
            limit = browser_host_settings.BROWSER_ENGINE_RECYCLE_MB
            memory = await engine.memory_mb()
            if engine is not self._engine or limit is None or memory is None or memory <= limit:
                return
            try:
                replacement = await self._launch()
            except (
                Exception
            ) as exc:  # the bloated engine still serves; the next session end retries
                log.error(
                    f"{LogTag.BROWSER} browser engine replacement failed to launch",
                    error_type=type(exc).__name__,
                )
                return
            log.warning(
                f"{LogTag.BROWSER} browser engine replaced over its memory limit; draining",
                browser={"operation": "recycle", "memory_mb": round(memory), "limit_mb": limit},
            )
            self._engine = replacement
            if self._engine_idle(engine):
                await self._stop_engine(engine)
            else:
                self._retiring.add(engine)

    async def _launch(self) -> Engine:
        engine, self._user_agent = await self._launch_engine(
            browser_host_settings.BROWSER_ENGINE,
            self._chromium,
            self._user_agent,
            self._egress[0].url if self._egress else None,
        )
        self._supervisors[engine] = asyncio.create_task(self._supervise(engine))
        if engine.kind is BrowserEngine.CHROMIUM:
            engine.root_mux.subscribe(crash_sink(partial(self._target_crashed, engine)))
        return engine

    def _target_crashed(self, engine: Engine, target_id: str) -> None:
        spawn_logged_task("browser_page_crashed", self._recover_page(engine, target_id))

    async def _recover_page(self, engine: Engine, target_id: str) -> None:
        """Reopen a crashed page in its session; workers and frames come back with their page."""
        target = TargetInfoReply.model_validate(
            await cdp_call(engine.root_mux, "Target.getTargetInfo", {"targetId": target_id})
        ).target_info
        session = next(
            (
                session
                for session in self._sessions.values()
                if session.engine is engine and session.context_id == target.browser_context_id
            ),
            None,
        )
        if (
            session is None
            or session.recovery is None
            or target.type != "page"
            or target.url is None
        ):
            return
        reopened = await session.recovery.reopen(target_id, target.url)
        log.set(browser={"session_id": session.session_id, "operation": "page_crashed"})
        log.warning(
            f"{LogTag.BROWSER} browser page crashed and was "
            + ("reopened" if reopened else "left blank: it had crashed moments before"),
            error_type="PageCrash",
        )

    async def _stop_engine(self, engine: Engine, *, graceful: bool = True) -> None:
        """Stop an engine: its supervisor goes first, so a deliberate stop never reads as a crash."""
        supervisor = self._supervisors.pop(engine, None)
        if supervisor is not None and supervisor is not asyncio.current_task():
            supervisor.cancel()
        await engine.shutdown(graceful=graceful)

    async def _supervise(self, engine: Engine) -> None:
        exit_reason = await engine.wait_failed()
        if self._stopping.is_set():
            return
        log.error(
            f"{LogTag.BROWSER} browser engine failed; its sessions are gone",
            error_type="EngineExit",
            browser={"operation": "engine_failed", "reason": exit_reason.value},
        )
        await self._engine_lost(engine)

    async def _engine_lost(self, engine: Engine) -> None:
        async with self._lock:
            dead = [s for s in self._sessions.values() if s.engine is engine]
            for session in dead:
                del self._sessions[session.session_id]
            self._slot_freed.notify_all()
        for session in dead:
            session.end_timers()
        async with self._engine_lock:
            self._retiring.discard(engine)
            # Killed first, so its sessions' sockets drop at once instead of awaiting a frozen peer.
            await self._stop_engine(engine, graceful=False)
            await asyncio.gather(*(session.mux.close() for session in dead))
            if engine is not self._engine or self._stopping.is_set():
                return
            self._engine = None
            try:
                self._engine = await self._launch()
            except Exception as exc:
                log.error(
                    f"{LogTag.BROWSER} browser engine could not be relaunched; the host exits",
                    error_type=type(exc).__name__,
                )
                self.failed = True
                self._on_fatal()
                return
        log.set(browser={"operation": "engine_relaunched", "dead_sessions": len(dead)})

    async def _estimate_session_cost_mb(self) -> float:
        """MB to reserve for the next session: the serving engine's measured average, floored.

        (engine memory - its memory at launch) / its sessions learns the real cost as
        sessions run; only the engine tree is charged, never the host around it.
        """
        floor = float(_SESSION_COST_FLOOR_MB)
        engine = self._engine
        if engine is None:
            return floor
        sessions = sum(1 for s in self._sessions.values() if s.engine is engine)
        memory = await engine.memory_mb()
        if sessions == 0 or memory is None:
            return floor
        return max(floor, (memory - engine.base_memory_mb) / sessions)

    async def _reserve_slot(self) -> None:
        """Admit one session when memory allows, else wait for a session to end, then 429.

        Admits while projected usage (current plus a reservation per in-flight
        create and this one) stays under the high watermark. The ceiling is a
        backstop, not the gate; 0 disables it.
        """
        refusals: list[AtCapacityError] = []
        try:
            async with asyncio.timeout(_ADMISSION_WAIT_SECONDS), self._lock:
                while True:
                    refusal = await self._admission_refusal()
                    if refusal is None:
                        self._pending_slots += 1
                        return
                    refusals.append(refusal)
                    await self._slot_freed.wait()
        except TimeoutError as exc:
            raise refusals[-1] from exc

    async def _admission_refusal(self) -> AtCapacityError | None:
        """Why one more session cannot be admitted right now, or None when it can."""
        used, limit = self._memory()
        ceiling = browser_host_settings.BROWSER_HOST_MAX_SESSIONS
        sessions, pending = len(self._sessions), self._pending_slots
        over_ceiling = ceiling > 0 and sessions + pending >= ceiling
        projected = used + (pending + 1) * await self._estimate_session_cost_mb()
        if (
            not over_ceiling
            and projected <= limit * browser_host_settings.BROWSER_HOST_MEMORY_HIGH_WATERMARK
        ):
            return None
        return AtCapacityError(
            HostAdmissionRefusal.SESSION_CEILING if over_ceiling else HostAdmissionRefusal.MEMORY,
            used_mb=used,
            limit_mb=limit,
            projected_mb=projected,
            sessions=sessions,
            pending=pending,
        )

    async def _focused_page_meta(self, session: HostSession) -> tuple[str | None, str | None]:
        """Read the session's page url and title; none while a heavy page holds its connection."""
        try:
            pages = await self.pages(session, timeout=BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS)
        except (CDPTimeoutError, CdpCommandError) as exc:
            # A heavy page holds its connection.
            log.warning(f"{LogTag.BROWSER} browser page meta unread", error_type=type(exc).__name__)
            return None, None
        front = _in_front(session, pages)
        return (front.url, front.title) if front is not None else (None, None)


def _hold_new_page(session: HostSession, frame: CdpFrame) -> None:
    """Hold each page the session opens at one pixel per CSS pixel, as its first one is."""
    if EventHead.model_validate(frame).method != _TARGET_CREATED:
        return
    opened = TargetCreatedEvent.model_validate(frame).params.target_info
    if (
        opened.type == "page"
        and opened.browser_context_id == session.context_id
        and opened.target_id != session.target_id
    ):
        spawn_logged_task("browser_page_opened", _hold_plain_if_open(session, opened.target_id))


async def _hold_plain_if_open(session: HostSession, target_id: str) -> None:
    try:
        await session.fit.hold_plain(target_id)
    except (CDPTimeoutError, CdpCommandError, CdpConnectionClosed):
        # Closed as soon as it opened, a popup needs no size.
        log.info(f"{LogTag.BROWSER} a page closed before it was sized")


def _in_front(session: HostSession, pages: list[TargetInfo]) -> TargetInfo | None:
    """Return the page in front, else the last that was and is still open, else the newest; None of none."""
    by_id = {page.target_id: page for page in pages}
    for preferred in (session.focused_target_id, *reversed(session.fronted), session.target_id):
        if preferred in by_id:
            return by_id[preferred]
    return pages[-1] if pages else None
