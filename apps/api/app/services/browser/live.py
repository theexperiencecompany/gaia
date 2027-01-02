"""A chat's live browsers, each kept across tool calls and runs, whichever run drives it.

Every browser is one host context under its own key (names.py): the chat's main one, or one
named for a part of a bigger job. It is driven from the user's sandbox (sandbox_runner).
This process keeps its copy of the record in memory; any other process reattaches over the
Redis record (store.py), and when Redis holds a newer record than this process's copy, Redis
wins: the copy is dropped. A renewer holds the host lease while the record lives and
releases the browser once its deadline passes: paused (kept to reopen where it was) when it
waited on the user, else closed. A user holds at most BROWSER_MAX_LIVE_PER_USER browsers;
opening another makes room by their oldest idle one. Every release, whoever asks for it
(browser_close, a run's end, a Stop, the idle window, the host losing it), goes through
end_browser, which takes the record so exactly one release runs. A process that dies leaves
the context to the host's own lease. An unattended run is refused a site where a step only
the user can take still waits on them (tasks.site_waiting_on_user).
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from hashlib import sha256
import time
from typing import TypeVar

from redis.exceptions import RedisError

from app.agents.core.background.executor_queue import get_lock_holder, parse_lock_value
from app.agents.core.background.run_stop import stop_requested
from app.agents.core.background.running_registry import RunningSubagents
from app.browser_host.page_reads import PASSWORD_SET
from app.browser_host.sandbox_wire import Answer, Asked, CheckAnswer, Question
from app.browser_host.wire import FieldValue
from app.constants.browser import (
    BROWSER_BLANK_URL,
    BROWSER_DEADLINE_CHECK_SECONDS,
    BROWSER_IN_USE,
    BROWSER_MAX_LIVE_PER_USER,
    BROWSER_OPENING_LEASE_SECONDS,
    BROWSER_OPENING_MAX_HOLD_SECONDS,
    BROWSER_OPENING_PREFIX,
    BROWSER_OPENING_RENEW_SECONDS,
    BROWSER_OPENING_WAIT_SECONDS,
    BROWSER_QUEUE_CHECK_SECONDS,
    BROWSER_QUEUE_WAIT_SECONDS,
    BROWSER_RESUMED,
    BROWSER_RESUMED_NOTHING_FILLED,
    BROWSER_RESUMED_PASSWORDS,
    OPENING_BUSY,
    SITE_WAITS_ON_USER,
    TOO_MANY_BROWSERS,
    USER_ONLY_WAITS,
    BrowserEnd,
    BrowserSessionStatus,
    EngineFailure,
    HandoffDecision,
    HandoffStatus,
    UserOnlyStep,
)
from app.constants.log_tags import LogTag
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import WorkOutcome
from app.schemas.browser import BrowserSecret, BrowserSessionSnapshot
from app.services.analytics_service import capture
from app.services.browser import host_client
from app.services.browser.drivers import subagent_at_work
from app.services.browser.ending import Ending, finish
from app.services.browser.exceptions import (
    BrowserConcurrencyLimit,
    BrowserHostFull,
    BrowserRecordStale,
    BrowserUnavailableError,
    BrowserWaitsOnUser,
)
from app.services.browser.host_provider import new_session_host_url
from app.services.browser.names import browser_key, conversation_of, named
from app.services.browser.paused import PausedBrowser, load_paused, save_paused, take_paused
from app.services.browser.queued import QueuedBrowser, leave_queue, note_queued
from app.services.browser.run_rules import unreachable
from app.services.browser.sandbox_runner import navigation_cell, run_cell
from app.services.browser.secrets import RunSecrets
from app.services.browser.session import (
    BrowserHostSession,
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
from app.services.browser.store import (
    BrowserRecord,
    BrowserRun,
    UserStep,
    chat_records,
    load_record,
    save_record,
    take_record,
    user_records,
)
from app.services.browser.tasks import site_waiting_on_user
from app.utils.background_tasks import IfCut, spawn_background_task
from app.utils.redis_lock import DistributedLock
from app.utils.url_safety import http_origin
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
    #: The executor run calling.
    stream_id: str | None
    #: The user's own recent words, verbatim: a value found in them is theirs, not a guess.
    said_by_user: tuple[str, ...] = ()
    #: A workflow's, trigger's or scheduled todo's run: nobody is there to take a user-only step.
    unattended: bool = False
    #: A temporary chat with memories off: its Python may not open the user's memory folders.
    memories_off: bool = False
    #: Which of the conversation's browsers; None for its main one.
    browser: str | None = None
    #: A subagent's run: it reports to the run that sent it, which is the one that can ask the user.
    worker: bool = False
    #: That subagent's own thread.
    thread_id: str | None = None

    @property
    def run(self) -> BrowserRun:
        """A fresh tally of the calling run."""
        return BrowserRun(stream_id=self.stream_id, subagent_thread_id=self.thread_id)

    def drives(self, run: BrowserRun) -> bool:
        """Whether the run on a browser is the calling one."""
        return (run.stream_id, run.subagent_thread_id) == (self.stream_id, self.thread_id)

    @property
    def key(self) -> str:
        """The key of the browser it drives."""
        return browser_key(self.conversation_id, self.browser)

    @property
    def said_so_far(self) -> str | None:
        """A digest of the user's words when a worker asks for them, so a later run can tell whether they said more."""
        if not self.worker:
            return None
        return _digest(self.said_by_user)


def _digest(words: tuple[str, ...]) -> str:
    # pragma: no mutate start — a digest is only ever compared with another made the same way
    return sha256("\n".join(words).encode()).hexdigest()
    # pragma: no mutate end


@dataclass
class LiveBrowser:
    """A live browser in this process: its record and the secrets the run gave."""

    owner: BrowserOwner
    record: BrowserRecord
    secrets: RunSecrets = field(default_factory=lambda: RunSecrets({}))
    #: Serialises the tool calls on this browser: a parallel call never acts on another's page.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    #: The newest step card still publishing; the next one waits on it, so cards stay in order.
    card_publish: asyncio.Task[None] | None = None
    #: Said to the executor with the next tool result: the browser was reopened from its pause.
    resume_note: str | None = None
    #: The runs (stream ids) whose cards already name this browser's session.
    runs_shown: set[str | None] = field(default_factory=set)

    @property
    def host(self) -> BrowserHostSession:
        return self.record.host

    def next_step(self) -> int:
        """Take the next step card's index."""
        self.record.steps += 1
        return self.record.steps

    def this_run(self) -> BrowserRun:
        """Return the tally of the run driving the browser now, started afresh when another run left it."""
        if not self.owner.drives(self.record.run):
            self.record.run = self.owner.run
        return self.record.run

    def take_resume_note(self) -> str | None:
        """Return, once, what the executor must hear first: the browser was reopened from its pause."""
        note, self.resume_note = self.resume_note, None
        return None if note is None else self.secrets.mask(note)

    async def url(self) -> str:
        """Return the URL of the page the user sees, as the host reads it."""
        info = await host_client.get_session(self.host)
        return info.url or ""

    def met_user_step(self, step: UserOnlyStep, url: str) -> None:
        """Note the page of a step only the user can take that holds a run back, which holds its site from unattended runs."""
        if step in USER_ONLY_WAITS:
            self.record.user_step = UserStep(
                url=url, met_by=self.owner.stream_id, said=self.owner.said_so_far
            )

    async def touch(self) -> None:
        """Save what the browser has shown and restart its idle window: the executor is using it again."""
        self.record.awaiting_user = False
        self.record.secret_names = sorted({*self.record.secret_names, *self.secrets.names})
        await _save(self.owner.key, self.record)

    @asynccontextmanager
    async def in_use(self) -> AsyncGenerator[LiveBrowser]:
        """Hold the browser for one tool call, saved afterwards unless that call released it."""
        async with self.lock:
            self.this_run()
            self.record.task_id = await _driving_task(self.owner)
            yield self
            if _LIVE.get(self.owner.key) is self:
                await self.touch()


async def _driving_task(owner: BrowserOwner) -> str | None:
    """Return the work whose run is owner's: the executor task on the busy lock, or a background subagent by its stream; None for neither."""
    holder = await get_lock_holder(owner.conversation_id)
    if holder is not None:
        stream_id, task_id = parse_lock_value(holder)
        if task_id and stream_id == owner.stream_id:
            return task_id
    return owner.stream_id if await subagent_at_work(owner.conversation_id, owner.run) else None


async def _is_driven(key: str, record: BrowserRecord) -> bool:
    """Whether a run is using the browser now, so no other may take its place.

    Any executor run counts for the main browser, which it may reach next; a named one is its own driver's.
    """
    conversation_id = conversation_of(key)
    holder = await get_lock_holder(conversation_id)
    if holder is not None and key == conversation_id:
        return True
    if (
        holder is not None
        and record.run.subagent_thread_id is None
        and parse_lock_value(holder)[0] == record.run.stream_id
    ):
        return True
    return await subagent_at_work(conversation_id, record.run)


#: This process's live browsers, by key.
_LIVE: dict[str, LiveBrowser] = {}
#: One open at a time per browser in this process.
_OPENING: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


def _connect(owner: BrowserOwner, record: BrowserRecord, secrets: RunSecrets) -> LiveBrowser:
    """Take the host context as this process's live browser and start holding its lease."""
    browser = LiveBrowser(owner=owner, record=record, secrets=secrets)
    _LIVE[owner.key] = browser
    spawn_background_task(_hold(browser), name="browser_lease", if_cut=IfCut.ENDLESS)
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
    record = await load_record(owner.key)
    live = _LIVE.get(owner.key)
    if record is not None and record.user_id != owner.user_id:
        # A conversation belongs to one user: another's call reaching its browser is a bug, not a miss.
        raise BrowserUnavailableError("This conversation's browser belongs to another user.")
    if record is not None and not owner.drives(record.run):
        if await subagent_at_work(owner.conversation_id, record.run):
            raise BrowserUnavailableError(BROWSER_IN_USE.format(name=named(record.name)))
    if owner.unattended:
        waited_on = record or await load_paused(owner.key)
        step = waited_on.user_step if waited_on else None
        await _hold_back_unattended(owner, step.url if step else None)
    if live is not None and record is not None and _in_sync(live, record):
        live.owner = owner
        return await _answered(live)
    if live is not None:
        # Gone, or moved on in another process: Redis wins over this copy.
        _drop(live)
    if record is None:
        paused = await take_paused(owner.key)
        return None if paused is None else await _answered(await _resume(owner, paused))
    # The host is the one witness of whether the context outlived this process.
    if (failure := await engine_failure(record.host)) is not None:
        log.warning(
            f"{LogTag.BROWSER} Live browser gone from its host; its record is dropped",
            failure=failure.value,
            browser={"session_id": record.host.session_id, "operation": "browser_reattach"},
        )
        await _end_unattended(owner.key, owner.user_id, BrowserEnd.HOST_GONE)
        return None
    return await _answered(_connect(owner, record, RunSecrets({})))


async def _answered(browser: LiveBrowser) -> LiveBrowser:
    """Settle a hand-off another run asked as carried on: this run reaching the browser acts on the user's reply.

    Their Done on the live page settles it before the run; a reply in chat is
    settled here.
    """
    handoff = browser.record.handoff
    if handoff is not None and _answers(browser.owner, handoff.asked_by, handoff.said):
        # The user's reply in chat is the decision, so it always carries a note.
        await settle_handoff(
            browser.owner.key,
            handoff.handoff_id,
            HandoffDecision.CONTINUE,
            with_note=True,
        )
    step = browser.record.user_step
    if step is not None and step.waiting and _answers(browser.owner, step.met_by, step.said):
        browser.record.answered_by_user()
    return browser


def _answers(owner: BrowserOwner, asked_by: str | None, said: str | None) -> bool:
    """Whether owner's run carries the user's answer to what another run asked them.

    The run a subagent reports to starts before the user has said a word: it carries none.
    """
    if asked_by == owner.stream_id:
        return False
    return said is None or said != _digest(owner.said_by_user)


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
    async with _OPENING[owner.key]:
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
async def _opening_for(user_id: str) -> AsyncGenerator[None]:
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
    """Open a browser now; a named one, part of a bigger job, waits its turn while there is no place, listed as queued."""
    gives_up = time.monotonic() + BROWSER_QUEUE_WAIT_SECONDS
    host_full = False  # pragma: no mutate — None reads the same
    try:
        while True:
            try:
                return await _open_now(owner, start_url, task, secrets, host_full=host_full)
            except BrowserConcurrencyLimit as exc:
                stopped = owner.stream_id is not None and await stop_requested(owner.stream_id)
                if owner.browser is None or stopped or time.monotonic() >= gives_up:
                    raise
                host_full = isinstance(exc, BrowserHostFull)
            await note_queued(
                owner.key, QueuedBrowser(name=owner.browser, task=secrets.redact(task))
            )
            await asyncio.sleep(BROWSER_QUEUE_CHECK_SECONDS)
    finally:
        if owner.browser is not None:
            await leave_queue(owner.key)


async def _open_now(
    owner: BrowserOwner, start_url: str, task: str, secrets: RunSecrets, *, host_full: bool
) -> LiveBrowser:
    async with _opening_for(owner.user_id):
        await _make_room(owner.user_id, host_full=host_full)
        host = await open_host_session(
            user_id=owner.user_id, host_url=new_session_host_url(), start_url=start_url
        )
        record = BrowserRecord(
            user_id=owner.user_id,
            host=host,
            task=secrets.redact(task),
            source=owner.source,
            opened_at=time.time(),
            name=owner.browser,
            run=owner.run,
        )
        try:
            await _save(owner.key, record)
            return _connect(owner, record, secrets)
        except BaseException:
            await _release_unshown(owner.key, host, owner.user_id)
            raise


async def _release_unshown(key: str, host: BrowserHostSession, user_id: str) -> None:
    """Release a context whose open or reopen failed before any card showed it."""
    await take_record(key)
    await release_host_session(host, user_id)


async def _make_room(user_id: str, *, host_full: bool) -> None:
    """Free a place when the user holds the most browsers they may, or the host had none left: their oldest idle one goes.

    Refuses when the user holds the most and none is idle. A named browser holds one part of a bigger job, so it is paused, never closed.
    """
    records = await user_records(user_id)
    most = len(records) >= BROWSER_MAX_LIVE_PER_USER
    if not (most or host_full):
        return
    idle = [(key, record) for key, record in records.items() if not await _is_driven(key, record)]
    if not idle:
        if most:
            raise BrowserConcurrencyLimit(TOO_MANY_BROWSERS.format(limit=len(records)))
        return
    # One waiting on the user goes last, and is paused rather than ended: its form outlives the cap.
    oldest, record = min(idle, key=lambda item: (item[1].waiting_on_user(), item[1].last_used()))
    if not _keeps_its_page(oldest, record):
        await _end_unattended(oldest, user_id, BrowserEnd.CAPPED)
        return
    conversation_id = conversation_of(oldest)
    show = ended_work_sink(conversation_id, user_id, await _running_work(conversation_id))
    await pause_browser(oldest, record, Ending.of(BrowserEnd.PAUSED), show)


async def _running_work(conversation_id: str) -> str | None:
    """Return a work of the chat that runs now, whose cards take what is no news to the user yet; None when none does."""
    holder = await get_lock_holder(conversation_id)
    if holder is not None and (task_id := parse_lock_value(holder)[1]):
        return task_id
    subagents = await RunningSubagents(conversation_id).live()
    return next((each.stream_id for each in subagents if each.stream_id), None)


async def _resume(owner: BrowserOwner, paused: PausedBrowser) -> LiveBrowser:
    """Reopen a paused browser on its page with its fields put back, telling the executor so with its next result."""
    if paused.user_id != owner.user_id:
        raise BrowserUnavailableError("This conversation's browser belongs to another user.")
    try:
        browser = await _open(owner, paused.url, paused.task, RunSecrets({}))
        try:
            await _reopen(browser, paused)
        except BaseException:
            _drop(browser)
            await _release_unshown(owner.key, browser.host, owner.user_id)
            raise
    except BaseException:
        # Kept to reopen once more: one failed reopen never loses the user's form.
        await save_paused(owner.key, paused)
        raise
    return browser


async def _reopen(browser: LiveBrowser, paused: PausedBrowser) -> None:
    """Take a newly opened browser to the paused page and put its fields back."""
    browser.record.secret_names = list(paused.secret_names)
    browser.record.user_step = paused.user_step
    browser.record.stopped = paused.stopped
    owner, host = browser.owner, browser.host
    navigated = await run_cell(
        owner.user_id,
        owner.key,
        host,
        navigation_cell(paused.url),
        _asks_nothing,
        hide_memories=owner.memories_off,
    )
    # The page, not the cell, says how it went: the gate may refuse the cell's load wait.
    load = await host_client.read_load(host)
    missed = navigated.error if load.url == BROWSER_BLANK_URL else unreachable(load)
    if missed:
        raise BrowserUnavailableError(f"Could not reopen {paused.url}: {missed}")
    # Only where the user typed it: a page may send the reopened browser on to another site.
    same_site = http_origin(load.url) == http_origin(paused.url)
    fillable = [field for field in paused.fields if same_site and field.value != PASSWORD_SET]
    await host_client.restore_fields(host, fillable)
    filled = "; ".join(f"{field.label} = {field.value}" for field in fillable)
    passwords = BROWSER_RESUMED_PASSWORDS if len(fillable) < len(paused.fields) else ""
    browser.resume_note = BROWSER_RESUMED.format(
        url=load.url, filled=(filled or BROWSER_RESUMED_NOTHING_FILLED) + passwords
    )
    await browser.touch()


async def _asks_nothing(question: Asked) -> Answer:
    """Turn down the load wait's own script, which Chrome 159 has the gate ask about; anything else is a bug."""
    if question["type"] == Question.CHECK:
        return CheckAnswer(permitted=False)
    raise BrowserUnavailableError(
        f"Reopening the page asked {question['type']}, which it never should."
    )


async def update_record(key: str, change: Callable[[BrowserRecord], _Result]) -> _Result | None:
    """Apply change to the conversation's browser record and save it; None when no browser is open.

    This process's copy is changed when it is the newest, so it stays attached;
    a write that lost to another is re-read and retried.
    """
    for _ in range(_UPDATE_ATTEMPTS):
        record = await load_record(key)
        if record is None:
            return None
        live = _LIVE.get(key)
        target = live.record if live is not None and _in_sync(live, record) else record
        result = change(target)
        try:
            await _save(key, target)
        except BrowserRecordStale:
            continue
        return result
    raise BrowserRecordStale(key)


async def settle_handoff(
    key: str, handoff_id: str, decision: HandoffDecision, *, with_note: bool
) -> HandoffStatus | None:
    """Settle the browser's waiting handoff with the user's decision and save the sign-ins it holds; None when it no longer waits on it."""

    def settle(record: BrowserRecord) -> tuple[HandoffStatus, BrowserRecord] | None:
        if record.handoff is None or record.handoff.handoff_id != handoff_id:
            return None
        return record.settle_handoff(decision), record

    settled = await update_record(key, settle)
    if settled is None:
        return None
    status, record = settled
    await save_open_logins(record.host, record.user_id)
    capture(
        UserId(record.user_id),
        BrowserHandoffResolved(decision=decision.value, with_note=with_note),
    )
    return status


async def end_browser(key: str, ending: Ending, show: CardSink) -> bool:
    """Release the conversation's browser and show its result card through show; False when none was open.

    Taking the record is the claim: whichever caller takes it releases, and the
    rest find nothing. This process's copy carries the photos published since its
    last save, so it is the one released when it is the newest.
    """
    record = await take_record(key)
    if record is None:
        return False
    live = _LIVE.get(key)
    if live is not None and live.host.session_id == record.host.session_id:
        if live.card_publish is not None:
            await asyncio.wait([live.card_publish])
        if live.record.generation == record.generation:
            record = live.record
        _drop(live)
    await finish(conversation_of(key), record, ending, show)
    return True


async def after_run(
    conversation_id: str,
    user_id: str,
    task_id: str | None,
    ended: WorkOutcome,
    *,
    waits_on_user: bool,
) -> None:
    """Settle the browsers an executor run leaves: the main one, and each named one it drove itself.

    A failed or stopped run's are released with it. One that ends waiting on the
    user (an ask, an approval) keeps them for as long as they may answer, and
    their cards in the run's work say they wait; one that just finished keeps
    them for the idle window. A named browser another run drove is that run's.
    """
    for key, record in (await chat_records(conversation_id)).items():
        if key == conversation_id or (task_id is not None and record.task_id == task_id):
            if ended is WorkOutcome.DONE:
                # A step stopped for approval waits on the user too, whoever asked for it.
                stopped = record.stopped is not None
                await _keep(key, task_id, waits_on_user=waits_on_user or stopped)
                continue
            end = BrowserEnd.STOPPED if ended is WorkOutcome.CANCELLED else BrowserEnd.RUN_FAILED
            show = ended_work_sink(conversation_id, user_id, task_id)
            await end_browser(key, Ending.of(end), show)


async def after_subagent(conversation_id: str, stream_id: str, *, stopped: bool) -> None:
    """Settle the browsers a background subagent leaves: closed on a Stop, else kept for the run it reports to.

    Kept after a failure too: what it filled in is there to carry on from.
    """
    for key, record in (await chat_records(conversation_id)).items():
        if record.task_id != stream_id:
            continue
        if stopped:
            show = work_sink(conversation_id, stream_id)
            await end_browser(key, Ending.of(BrowserEnd.STOPPED), show)
        else:
            await _keep(key, stream_id, waits_on_user=True)


async def _keep(key: str, task_id: str | None, *, waits_on_user: bool) -> None:
    """Leave a browser open for the next run; one the user is asked about says so on its work's card."""
    kept = await update_record(key, lambda record: _mark_awaiting(record, waits_on_user))
    if kept is None or not waits_on_user or task_id is None:
        return
    waiting = BrowserSessionSnapshot(
        task=kept.task,
        status=BrowserSessionStatus.AWAITING_USER,
        session_id=kept.host.session_id,
        browser=kept.name,
    )
    # pragma: no mutate start — a work's cards take no words: its reply says them
    await work_sink(conversation_of(key), task_id)(card_entry(waiting), kept.task)
    # pragma: no mutate end


def _mark_awaiting(record: BrowserRecord, waiting: bool) -> BrowserRecord:
    record.awaiting_user = waiting
    return record


async def _save(key: str, record: BrowserRecord) -> None:
    """Write the record and hold its host context exactly as long as it lives.

    The write, by whichever process makes it, is the one owner of how long the browser
    lives: a process that goes away (a deploy, a crash) leaves a context its host holds
    as long as the record still promises.
    """
    lifetime = await save_record(key, record)
    await host_client.renew_session_lease(record.host, lifetime)


async def _hold(browser: LiveBrowser) -> None:
    """Release the browser this process holds once its deadline passes, or once its host lost it."""
    while _LIVE.get(browser.owner.key) is browser:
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
    key = browser.owner.key
    record = await load_record(key)
    if record is None or record.host.session_id != browser.host.session_id:
        # Released elsewhere: that release already did everything but forget this copy.
        _drop(browser)
        return False
    if time.time() >= record.deadline:
        log.info(
            f"{LogTag.BROWSER} Live browser unused past its window; releasing it",
            browser={"session_id": browser.host.session_id, "operation": "browser_idle"},
        )
        if _keeps_its_page(key, record):
            await pause_browser(
                key,
                record,
                *_unattended(key, record.user_id, BrowserEnd.PAUSED),
            )
        else:
            await _end_unattended(key, record.user_id, BrowserEnd.IDLE)
        return False
    # A host that does not answer now may next time; only one that lost the session ends it.
    if await engine_failure(record.host) is EngineFailure.SESSION_GONE:
        log.warning(
            f"{LogTag.BROWSER} Live browser gone from its host",
            browser={"session_id": browser.host.session_id, "operation": "browser_check"},
        )
        await _end_unattended(key, record.user_id, BrowserEnd.HOST_GONE)
        return False
    return True


def _keeps_its_page(key: str, record: BrowserRecord) -> bool:
    """Whether a browser no run uses is paused rather than closed: the user is asked about it, or it is one part of a bigger job."""
    return record.waiting_on_user() or key != conversation_of(key)


async def filled_fields(key: str, record: BrowserRecord) -> list[FieldValue]:
    """Return what the page's fields hold as a person may read it: one holding a secret only as set."""
    host = record.host
    live = _LIVE.get(key)
    # Its secrets even when another process wrote the record since: they keep a typed one out.
    held = live is not None and live.host.session_id == host.session_id
    secrets = live.secrets if live is not None and held else RunSecrets({})
    fields = await host_client.read_fields(host)
    secrets.hold_unmaskable(record.secret_names, (field.value for field in fields))
    return [_kept(field, secrets) for field in fields]


async def pause_browser(key: str, record: BrowserRecord, ending: Ending, show: CardSink) -> None:
    """Release a browser its task still needs, keeping what reopens it where it was."""
    host = record.host
    try:
        info = await host_client.get_session(host)
        fields = await filled_fields(key, record)
    except Exception:
        # A page that cannot be read cannot be reopened as it was: the browser is gone.
        await _end_unattended(key, record.user_id, BrowserEnd.HOST_GONE)
        raise
    paused = PausedBrowser(
        user_id=record.user_id,
        name=record.name,
        task=record.task,
        source=record.source,
        url=info.url or "",
        fields=fields,
        secret_names=record.secret_names,
        user_step=record.user_step,
        handoff_id=record.handoff.handoff_id if record.handoff else None,
        stopped=record.stopped,
    )
    # Saved before the record is taken, so a reply landing mid-release finds the pause.
    await save_paused(key, paused)
    if not await end_browser(key, ending, show):
        await take_paused(key)


def _kept(field: FieldValue, secrets: RunSecrets) -> FieldValue:
    """Return a field as a pause keeps it: one holding a secret only as set, like a password."""
    if secrets.redact(field.value) == field.value:
        return field
    return FieldValue(label=field.label, value=PASSWORD_SET)


async def _end_unattended(key: str, user_id: str, end: BrowserEnd) -> bool:
    """Release a browser no run is reporting on: its card goes to the chat as a notice; False when none was open."""
    return await end_browser(key, *_unattended(key, user_id, end))


def _unattended(key: str, user_id: str, end: BrowserEnd) -> tuple[Ending, CardSink]:
    """Return the ending and the sink of a browser no run is reporting on: stock words, as a notice."""
    return Ending.of(end), notice_sink(conversation_of(key), user_id)


def _drop(browser: LiveBrowser) -> None:
    """Forget the browser in this process and close what it opened, leaving the host context as it is."""
    if _LIVE.get(browser.owner.key) is not browser:
        return
    del _LIVE[browser.owner.key]
