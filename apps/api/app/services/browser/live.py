"""One conversation's live browser, kept across the executor's tool calls and runs.

The executor's browser tools share one host context per conversation. This
process keeps its Browser-Use session in memory; any other process reattaches
over the Redis record (store.py), and when Redis holds a newer record than
this process's copy, Redis wins: the copy and its connection are dropped. A
renewer holds the host lease while the record lives and releases the browser
once its deadline passes: paused (kept to reopen where it was) when it waited on
the user, else closed. A user holds at most BROWSER_MAX_LIVE_PER_USER
browsers; opening another closes their oldest idle one. Every release, whoever asks for it (browser_close,
a run's end, a Stop, the idle window, the host losing it), goes through
end_browser, which takes the record so exactly one release runs. A process
that dies leaves the context to the host's own lease. An unattended run is
refused a site where a step only the user can take still waits on them
(tasks.site_waiting_on_user).
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
import time
from typing import TypeVar

from redis.exceptions import RedisError

from app.agents.core.background.executor_queue import get_lock_holder, parse_lock_value
from app.constants.browser import (
    BROWSER_AGENT_NAME,
    BROWSER_DEADLINE_CHECK_SECONDS,
    BROWSER_MAX_LIVE_PER_USER,
    BROWSER_OPENING_LEASE_SECONDS,
    BROWSER_OPENING_MAX_HOLD_SECONDS,
    BROWSER_OPENING_PREFIX,
    BROWSER_OPENING_RENEW_SECONDS,
    BROWSER_OPENING_WAIT_SECONDS,
    BROWSER_RESUMED,
    BROWSER_RESUMED_NOTHING_FILLED,
    BROWSER_RESUMED_PASSWORDS,
    OPENING_BUSY,
    SECRETS_NOT_HELD,
    SECRETS_UNKNOWN,
    SITE_WAITS_ON_USER,
    TOO_MANY_BROWSERS,
    USER_ONLY_WAITS,
    BrowserEnd,
    BrowserSessionStatus,
    EngineFailure,
    HandoffDecision,
    HandoffStatus,
    StepOutcome,
    UserOnlyStep,
)
from app.constants.log_tags import LogTag
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import WorkOutcome
from app.schemas.browser import BrowserSecret, BrowserSessionSnapshot
from app.services.analytics_service import capture
from app.services.browser import host_client
from app.services.browser.driver.page import PASSWORD_SET, FieldValue, PageDriver
from app.services.browser.ending import Ending, finish
from app.services.browser.exceptions import (
    BrowserConcurrencyLimit,
    BrowserRecordStale,
    BrowserUnavailableError,
    BrowserWaitsOnUser,
)
from app.services.browser.jev.gateway import JevDecider
from app.services.browser.metering import ModelCall, meter_call
from app.services.browser.paused import PausedBrowser, load_paused, save_paused, take_paused
from app.services.browser.secrets import RunSecrets
from app.services.browser.session import (
    BrowserHostSession,
    chrome_host_url,
    engine_failure,
    open_host_session,
    release_host_session,
    save_open_logins,
)
from app.services.browser.sinks import (
    CardSink,
    card_entry,
    ended_work_sink,
    notice_sink,
    work_sink,
)
from app.services.browser.steps import Navigate, StepKind
from app.services.browser.store import (
    BrowserRecord,
    BrowserRun,
    UserStep,
    load_record,
    save_record,
    take_record,
    user_records,
)
from app.services.browser.tasks import site_waiting_on_user
from app.utils.background_tasks import spawn_background_task
from app.utils.redis_lock import DistributedLock
from app.utils.sites import PLACEHOLDER
from shared.py.analytics import UserId
from shared.py.analytics.catalog.browser import BrowserHandoffResolved
from shared.py.wide_events import log

_Result = TypeVar("_Result")
#: How often a record update re-reads and retries after another write came first.
_UPDATE_ATTEMPTS = 3


@dataclass(frozen=True)
class BrowserOwner:
    """Whose browser a tool call drives: the user, their conversation, and the run it is metered to."""

    user_id: str
    conversation_id: str
    root_request_id: str | None
    #: Where the conversation lives: the history and the analytics name it.
    source: ConversationSource | None
    #: The executor run calling: a stop asked of it stops a Jev burst too.
    stream_id: str | None
    #: The user's own recent words, verbatim: a value found in them is theirs, not a guess.
    said_by_user: tuple[str, ...] = ()
    #: A workflow's, trigger's or scheduled todo's run: nobody is there to take a user-only step.
    unattended: bool = False


@dataclass
class LiveBrowser:
    """A live browser in this process: its record, Browser-Use session and what the run learned."""

    owner: BrowserOwner
    record: BrowserRecord
    driver: PageDriver
    secrets: RunSecrets = field(default_factory=lambda: RunSecrets({}))
    #: Serialises the tool calls on this browser: a parallel call never acts on another's page.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    #: Whether this process has taken a snapshot, so element numbers mean something here.
    snapshotted: bool = False
    #: Jev's decisions client, opened at the browser's first burst and closed with it.
    jev_client: JevDecider | None = None
    #: The newest step card still publishing; the next one waits on it, so cards stay in order.
    card_publish: asyncio.Task[None] | None = None
    #: What the browser opens lazily (Jev's decisions client) is closed with.
    scope: AsyncExitStack = field(default_factory=AsyncExitStack)
    #: Said to the executor with the next tool result: the browser was reopened from its pause.
    resume_note: str | None = None
    #: What ended the tool call under way, logged with its answer (browser_tools).
    outcome: StepOutcome = StepOutcome.DONE
    #: The runs (stream ids) whose cards already name this browser's session.
    runs_shown: set[str | None] = field(default_factory=set)

    @property
    def host(self) -> BrowserHostSession:
        return self.record.host

    def meter(self, call: ModelCall) -> None:
        """Charge one of the browser's own model calls (Jev, page reads) to its owner."""
        meter_call(
            call,
            user_id=self.owner.user_id,
            conversation_id=self.owner.conversation_id,
            root_request_id=self.owner.root_request_id,
            agent_name=BROWSER_AGENT_NAME,
        )

    def next_step(self) -> int:
        """Take the next step card's index."""
        self.record.steps += 1
        return self.record.steps

    def this_run(self) -> BrowserRun:
        """Return the tally of the run driving the browser now, started afresh when another run left it."""
        if self.record.run.stream_id != self.owner.stream_id:
            self.record.run = BrowserRun(stream_id=self.owner.stream_id)
        return self.record.run

    def said(self, text: str) -> str:
        """Return a tool result, led once by what the executor must hear first: the browser was reopened."""
        note, self.resume_note = self.resume_note, None
        return text if note is None else f"{self.secrets.mask(note)}\n{text}"

    def unusable_secrets(self, text: str) -> str | None:
        """Say why text's placeholders cannot be typed by this process; None when every one can."""
        named = set(PLACEHOLDER.findall(text))
        held = set(self.secrets.names)
        if missing := sorted(named - held - set(self.record.secret_names)):
            return SECRETS_UNKNOWN.format(names=", ".join(missing))
        if lost := sorted(named - held):
            return SECRETS_NOT_HELD.format(names=", ".join(lost))
        return None

    async def met_user_step(self, step: UserOnlyStep) -> None:
        """Note the page of a step only the user can take that holds a run back, which holds its site from unattended runs."""
        if step in USER_ONLY_WAITS:
            url = await self.driver.url()
            self.record.user_step = UserStep(url=url, met_by=self.owner.stream_id)

    async def touch(self) -> None:
        """Save what the browser has shown and restart its idle window: the executor is using it again."""
        self.record.awaiting_user = False
        self.record.secret_names = sorted({*self.record.secret_names, *self.secrets.names})
        await _save(self.owner.conversation_id, self.record)

    @asynccontextmanager
    async def in_use(self) -> AsyncIterator[LiveBrowser]:
        """Hold the browser for one tool call, saved afterwards unless that call released it."""
        async with self.lock:
            self.this_run()
            self.record.task_id = await _driving_task(self.owner)
            yield self
            if _LIVE.get(self.owner.conversation_id) is self:
                await self.touch()


async def _driving_task(owner: BrowserOwner) -> str | None:
    """Return the executor task whose run is owner's, read off the conversation's busy lock; None when owner's run holds no lock."""
    holder = await get_lock_holder(owner.conversation_id)
    if holder is None:
        return None
    stream_id, task_id = parse_lock_value(holder)
    return task_id if task_id and stream_id == owner.stream_id else None


#: This process's live browsers, by conversation.
_LIVE: dict[str, LiveBrowser] = {}
#: One open at a time per conversation in this process.
_OPENING: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


async def _connect(owner: BrowserOwner, record: BrowserRecord, secrets: RunSecrets) -> LiveBrowser:
    """Attach to the host context and start holding its lease."""
    host = record.host
    driver = await PageDriver.connect(
        cdp_url=host.cdp_url, user_id=owner.user_id, fortress=host.fortress, engine=host.engine
    )
    browser = LiveBrowser(owner=owner, record=record, driver=driver, secrets=secrets)
    _LIVE[owner.conversation_id] = browser
    spawn_background_task(_hold(browser), name="browser_lease")
    return browser


def _in_sync(browser: LiveBrowser | None, record: BrowserRecord) -> bool:
    """Whether this process's copy is the record Redis holds: the same context at the same generation."""
    return (
        browser is not None
        and browser.host.session_id == record.host.session_id
        and browser.record.generation == record.generation
    )


async def attached_browser(owner: BrowserOwner) -> LiveBrowser | None:
    """Return the conversation's live browser, reattaching to it from its record; None when none is open."""
    record = await load_record(owner.conversation_id)
    live = _LIVE.get(owner.conversation_id)
    if record is not None and record.user_id != owner.user_id:
        # A conversation belongs to one user: another's call reaching its browser is a bug, not a miss.
        raise BrowserUnavailableError("This conversation's browser belongs to another user.")
    if owner.unattended:
        waited_on = record or await load_paused(owner.conversation_id)
        step = waited_on.user_step if waited_on else None
        await _hold_back_unattended(owner, step.url if step else None)
    if live is not None and record is not None and _in_sync(live, record):
        live.owner = owner
        return await _answered(live)
    if live is not None:
        # Gone, or moved on in another process: Redis wins, and this copy's element numbers go with it.
        await _drop(live)
    if record is None:
        paused = await take_paused(owner.conversation_id)
        return None if paused is None else await _answered(await _resume(owner, paused))
    # The host is the one witness of whether the context outlived this process.
    if (failure := await engine_failure(record.host)) is not None:
        log.warning(
            f"{LogTag.BROWSER} Live browser gone from its host; its record is dropped",
            failure=failure.value,
            browser={"session_id": record.host.session_id, "operation": "browser_reattach"},
        )
        await _end_unattended(owner.conversation_id, owner.user_id, BrowserEnd.HOST_GONE)
        return None
    return await _answered(await _connect(owner, record, RunSecrets({})))


@dataclass(frozen=True)
class BrowserPeek:
    """A live browser as a reader sees it, never using it: the approval gate's view of the page."""

    session_id: str
    driver: PageDriver
    #: Whether the executor's last snapshot numbered the elements on driver.
    snapshotted: bool


@asynccontextmanager
async def peeked_browser(user_id: str, conversation_id: str) -> AsyncIterator[BrowserPeek | None]:
    """Read the conversation's live browser as it is; None when none is live.

    Nothing about the browser changes: no owner is set, no run tallied, nothing
    saved, a paused browser is not reopened, and another process's browser is
    read over a connection closed afterwards.
    """
    record = await load_record(conversation_id)
    if record is None:
        yield None
        return
    if record.user_id != user_id:
        raise BrowserUnavailableError("This conversation's browser belongs to another user.")
    live = _LIVE.get(conversation_id)
    if live is not None and _in_sync(live, record):
        async with live.lock:
            yield BrowserPeek(record.host.session_id, live.driver, live.snapshotted)
        return
    host = record.host
    driver = await PageDriver.connect(
        cdp_url=host.cdp_url, user_id=user_id, fortress=host.fortress, engine=host.engine
    )
    try:
        yield BrowserPeek(host.session_id, driver, snapshotted=False)
    finally:
        await driver.disconnect()


async def _answered(browser: LiveBrowser) -> LiveBrowser:
    """Settle a hand-off another run asked as carried on: this run reaching the browser acts on the user's reply.

    Their Done on the live page settles it before the run; a reply in chat is
    settled here.
    """
    handoff = browser.record.handoff
    if handoff is not None and handoff.asked_by != browser.owner.stream_id:
        # The user's reply in chat is the decision, so it always carries a note.
        await settle_handoff(
            browser.owner.conversation_id,
            handoff.handoff_id,
            HandoffDecision.CONTINUE,
            with_note=True,
        )
    step = browser.record.user_step
    if step is not None and step.waiting and step.met_by != browser.owner.stream_id:
        browser.record.answered_by_user()
    return browser


async def open_browser(
    owner: BrowserOwner,
    start_url: str,
    task: str,
    secrets: dict[str, BrowserSecret],
    charge: Callable[[], Awaitable[None]],
) -> tuple[LiveBrowser, bool]:
    """Return the conversation's live browser, opening one for task seeded for start_url's site when none is; True when it was opened now.

    charge runs only before a new browser opens (the plan quota), and raises to refuse it.
    """
    await _hold_back_unattended(owner, start_url)
    # Two opens in one model turn would otherwise both find none and open two contexts.
    async with _OPENING[owner.conversation_id]:
        browser = await attached_browser(owner)
        if browser is not None:
            browser.secrets.add(secrets)
            return browser, False
        await charge()
        return await _open(owner, start_url, task, RunSecrets(secrets)), True


async def _hold_back_unattended(owner: BrowserOwner, url: str | None) -> None:
    """Refuse an unattended run a site where a step only the user can take still waits on them."""
    if not owner.unattended:
        return
    if (site := await site_waiting_on_user(owner.user_id, url, owner.stream_id)) is not None:
        log.set(browser={"refused": "site_waiting_on_user", "blocked_site": site})
        raise BrowserWaitsOnUser(SITE_WAITS_ON_USER.format(site=site))


@asynccontextmanager
async def _opening_for(user_id: str) -> AsyncIterator[None]:
    """Hold the user's opening lock, so their opens count room under the cap one at a time; refuse when it stays taken."""
    lock = DistributedLock(
        f"{BROWSER_OPENING_PREFIX}{user_id}",
        lease_seconds=BROWSER_OPENING_LEASE_SECONDS,
        acquire_timeout_seconds=BROWSER_OPENING_WAIT_SECONDS,
        renew_seconds=BROWSER_OPENING_RENEW_SECONDS,
        max_hold_seconds=BROWSER_OPENING_MAX_HOLD_SECONDS,
    )
    async with lock.hold() as held:
        if not held:
            raise BrowserUnavailableError(OPENING_BUSY)
        yield


async def _open(owner: BrowserOwner, start_url: str, task: str, secrets: RunSecrets) -> LiveBrowser:
    async with _opening_for(owner.user_id):
        await _make_room(owner.user_id)
        host = await open_host_session(
            user_id=owner.user_id, host_url=chrome_host_url(), start_url=start_url
        )
        record = BrowserRecord(
            user_id=owner.user_id,
            host=host,
            task=secrets.redact(task),
            source=owner.source,
            opened_at=time.time(),
        )
        try:
            await _save(owner.conversation_id, record)
            return await _connect(owner, record, secrets)
        except BaseException:
            await _release_unshown(owner.conversation_id, host, owner.user_id)
            raise


async def _release_unshown(conversation_id: str, host: BrowserHostSession, user_id: str) -> None:
    """Release a context whose open or reopen failed before any card showed it."""
    await take_record(conversation_id)
    await release_host_session(host, user_id)


async def _make_room(user_id: str) -> None:
    """Close the user's oldest idle browser when they hold the most they may; refuse when none is idle."""
    records = await user_records(user_id)
    if len(records) < BROWSER_MAX_LIVE_PER_USER:
        return
    # Idle: no executor run holds its conversation, so nothing is driving it.
    idle = [(cid, record) for cid, record in records.items() if await get_lock_holder(cid) is None]
    if not idle:
        raise BrowserConcurrencyLimit(TOO_MANY_BROWSERS.format(limit=len(records)))
    # One waiting on the user goes last, and is paused rather than ended: its form outlives the cap.
    oldest, record = min(idle, key=lambda item: (item[1].waiting_on_user(), item[1].last_used()))
    if not record.waiting_on_user():
        await _end_unattended(oldest, user_id, BrowserEnd.CAPPED)
        return
    live = _LIVE.get(oldest)
    secrets = live.secrets if live is not None and _in_sync(live, record) else RunSecrets({})
    async with peeked_browser(user_id, oldest) as peek:
        if peek is not None:
            await _pause(oldest, record, peek.driver, secrets)


async def _resume(owner: BrowserOwner, paused: PausedBrowser) -> LiveBrowser:
    """Reopen a paused browser on its page with its fields put back, telling the executor so with its next result."""
    if paused.user_id != owner.user_id:
        raise BrowserUnavailableError("This conversation's browser belongs to another user.")
    try:
        browser = await _open(owner, paused.url, paused.task, RunSecrets({}))
        try:
            await _reopen(browser, paused)
        except BaseException:
            await _drop(browser)
            await _release_unshown(owner.conversation_id, browser.host, owner.user_id)
            raise
    except BaseException:
        # Kept to reopen once more: one failed reopen never loses the user's form.
        await save_paused(owner.conversation_id, paused)
        raise
    return browser


async def _reopen(browser: LiveBrowser, paused: PausedBrowser) -> None:
    """Take a newly opened browser to the paused page and put its fields back."""
    opening = Navigate(action=StepKind.NAVIGATE, url=paused.url)
    browser.record.guesses = dict(paused.guesses)
    browser.record.secret_names = list(paused.secret_names)
    browser.record.user_step = paused.user_step
    navigated = await browser.driver.run_step(opening, None)
    if navigated.error:
        raise BrowserUnavailableError(f"Could not reopen {paused.url}: {navigated.error}")
    fillable = [field for field in paused.fields if field.value != PASSWORD_SET]
    await browser.driver.restore_fields(fillable)
    filled = "; ".join(f"{field.label} = {field.value}" for field in fillable)
    passwords = BROWSER_RESUMED_PASSWORDS if len(fillable) < len(paused.fields) else ""
    browser.resume_note = BROWSER_RESUMED.format(
        url=paused.url, filled=(filled or BROWSER_RESUMED_NOTHING_FILLED) + passwords
    )
    await browser.touch()


async def update_record(
    conversation_id: str, change: Callable[[BrowserRecord], _Result]
) -> _Result | None:
    """Apply change to the conversation's browser record and save it; None when no browser is open.

    This process's copy is changed when it is the newest, so it stays attached;
    a write that lost to another is re-read and retried.
    """
    for _ in range(_UPDATE_ATTEMPTS):
        record = await load_record(conversation_id)
        if record is None:
            return None
        live = _LIVE.get(conversation_id)
        target = live.record if live is not None and _in_sync(live, record) else record
        result = change(target)
        try:
            await _save(conversation_id, target)
        except BrowserRecordStale:
            continue
        return result
    raise BrowserRecordStale(conversation_id)


async def settle_handoff(
    conversation_id: str, handoff_id: str, decision: HandoffDecision, *, with_note: bool
) -> HandoffStatus | None:
    """Settle the browser's waiting handoff with the user's decision and save the sign-ins it holds; None when it no longer waits on it."""

    def settle(record: BrowserRecord) -> tuple[HandoffStatus, BrowserRecord] | None:
        if record.handoff is None or record.handoff.handoff_id != handoff_id:
            return None
        return record.settle_handoff(decision), record

    settled = await update_record(conversation_id, settle)
    if settled is None:
        return None
    status, record = settled
    await save_open_logins(record.host, record.user_id)
    capture(
        UserId(record.user_id),
        BrowserHandoffResolved(decision=decision.value, with_note=with_note),
    )
    return status


async def end_browser(conversation_id: str, ending: Ending, show: CardSink) -> bool:
    """Release the conversation's browser and show its result card through show; False when none was open.

    Taking the record is the claim: whichever caller takes it releases, and the
    rest find nothing. This process's copy carries the photos published since its
    last save, so it is the one released when it is the newest.
    """
    record = await take_record(conversation_id)
    if record is None:
        return False
    live = _LIVE.get(conversation_id)
    if live is not None and live.host.session_id == record.host.session_id:
        if live.card_publish is not None:
            await asyncio.wait([live.card_publish])
        if live.record.generation == record.generation:
            record = live.record
        await _drop(live)
    await finish(conversation_id, record, ending, show)
    return True


async def after_run(
    conversation_id: str,
    user_id: str,
    task_id: str | None,
    ended: WorkOutcome,
    *,
    waits_on_user: bool,
) -> None:
    """Settle the browser an executor run leaves: released with the run when it failed or was stopped, else kept.

    A run that ends waiting on the user (an ask, an approval) keeps the browser
    for as long as they may answer, and its card in the run's work says it waits;
    one that just finished keeps it for the idle window.
    """
    if ended is WorkOutcome.DONE:
        kept = await update_record(
            conversation_id, lambda record: _mark_awaiting(record, waits_on_user)
        )
        if kept is not None and waits_on_user and task_id is not None:
            waiting = BrowserSessionSnapshot(
                task=kept.task,
                status=BrowserSessionStatus.AWAITING_USER,
                session_id=kept.host.session_id,
            )
            # pragma: no mutate start — a work's cards take no words: its reply says them
            await work_sink(conversation_id, task_id)(card_entry(waiting), kept.task)
            # pragma: no mutate end
        return
    end = BrowserEnd.STOPPED if ended is WorkOutcome.CANCELLED else BrowserEnd.RUN_FAILED
    await end_browser(
        conversation_id, Ending.of(end), ended_work_sink(conversation_id, user_id, task_id)
    )


def _mark_awaiting(record: BrowserRecord, waiting: bool) -> BrowserRecord:
    record.awaiting_user = waiting
    return record


async def _save(conversation_id: str, record: BrowserRecord) -> None:
    """Write the record and hold its host context exactly as long as it lives.

    The write, by whichever process makes it, is the one owner of how long the browser
    lives: a process that goes away (a deploy, a crash) leaves a context its host holds
    as long as the record still promises.
    """
    lifetime = await save_record(conversation_id, record)
    await host_client.renew_session_lease(record.host.session_id, record.host.host_url, lifetime)


async def _hold(browser: LiveBrowser) -> None:
    """Release the browser this process holds once its deadline passes, or once its host lost it."""
    while _LIVE.get(browser.owner.conversation_id) is browser:
        await asyncio.sleep(BROWSER_DEADLINE_CHECK_SECONDS)
        try:
            if not await _hold_beat(browser):
                return
        except (RedisError, BrowserUnavailableError) as exc:
            # The next check tries again.
            log.warning(
                f"{LogTag.BROWSER} Live browser check failed",
                error_type=type(exc).__name__,
                browser={"session_id": browser.host.session_id, "operation": "browser_check"},
            )


async def _hold_beat(browser: LiveBrowser) -> bool:
    """Check the browser once; False once it is released, here or elsewhere."""
    conversation_id = browser.owner.conversation_id
    record = await load_record(conversation_id)
    if record is None or record.host.session_id != browser.host.session_id:
        # Released elsewhere: that release already did everything but forget this copy.
        await _drop(browser)
        return False
    if time.time() >= record.deadline:
        log.info(
            f"{LogTag.BROWSER} Live browser unused past its window; releasing it",
            browser={"session_id": browser.host.session_id, "operation": "browser_idle"},
        )
        if record.waiting_on_user():
            await _pause(conversation_id, record, browser.driver, browser.secrets)
        else:
            await _end_unattended(conversation_id, record.user_id, BrowserEnd.IDLE)
        return False
    # A host that does not answer now may next time; only one that lost the session ends it.
    if await engine_failure(record.host) is EngineFailure.SESSION_GONE:
        log.warning(
            f"{LogTag.BROWSER} Live browser gone from its host",
            browser={"session_id": browser.host.session_id, "operation": "browser_check"},
        )
        await _end_unattended(conversation_id, record.user_id, BrowserEnd.HOST_GONE)
        return False
    return True


async def _pause(
    conversation_id: str, record: BrowserRecord, driver: PageDriver, secrets: RunSecrets
) -> None:
    """Release a browser that waited on the user too long, keeping what reopens it where it was."""
    try:
        page = await driver.read()
    except Exception:
        # A page that cannot be read cannot be reopened as it was: the browser is gone.
        await _end_unattended(conversation_id, record.user_id, BrowserEnd.HOST_GONE)
        raise
    secrets.hold_unmaskable(record.secret_names, (field.value for field in page.field_values))
    paused = PausedBrowser(
        user_id=record.user_id,
        task=record.task,
        source=record.source,
        url=page.url,
        fields=[_kept(field, secrets) for field in page.field_values],
        guesses=record.guesses,
        secret_names=record.secret_names,
        user_step=record.user_step,
    )
    # Saved before the record is taken, so a reply landing mid-release finds the pause.
    await save_paused(conversation_id, paused)
    if not await _end_unattended(conversation_id, record.user_id, BrowserEnd.PAUSED):
        await take_paused(conversation_id)


def _kept(field: FieldValue, secrets: RunSecrets) -> FieldValue:
    """Return a field as a pause keeps it: one holding a secret only as set, like a password."""
    if secrets.redact(field.value) == field.value:
        return field
    return FieldValue(label=field.label, value=PASSWORD_SET)


async def _end_unattended(conversation_id: str, user_id: str, end: BrowserEnd) -> bool:
    """Release a browser no run is reporting on: its card goes to the chat as a notice; False when none was open."""
    return await end_browser(conversation_id, Ending.of(end), notice_sink(conversation_id, user_id))


async def _drop(browser: LiveBrowser) -> None:
    """Forget the browser in this process and close what it opened, leaving the host context as it is."""
    if _LIVE.get(browser.owner.conversation_id) is not browser:
        return
    del _LIVE[browser.owner.conversation_id]
    await browser.scope.aclose()
    await browser.driver.disconnect()
