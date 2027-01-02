"""A chat's live browsers as Redis holds them, each under its key (names.py), so any process can reattach.

The record names the host context and what the browser has shown so far (its
step count, its photos for the recap). Every write is the next generation of
the record: a process holding an older one lost the race, and Redis wins. Its
deadline is the idle window, or the window the user has to answer while the
executor waits on them; its holder releases it once that passes, and its TTL
outlasts the deadline by a grace the holder always checks within. The session
registry entries (registry.py), the session's and its waiting handoff's, are
written, renewed and deleted with it. Secrets
never leave the process that was given them; only their names are recorded.
"""

from __future__ import annotations

import time

from pydantic import BaseModel, Field
from redis.exceptions import WatchError

from app.constants.browser import (
    BROWSER_AWAIT_USER_SECONDS,
    BROWSER_CARRIED_APPROVAL_SECONDS,
    BROWSER_CHAT_PREFIX,
    BROWSER_IDLE_SECONDS,
    BROWSER_PAUSED_SECONDS,
    BROWSER_RECORD_PREFIX,
    BROWSER_RELEASE_GRACE_SECONDS,
    BROWSER_USER_PREFIX,
    HANDOFF_DECISION_STATUS,
    BrowserTool,
    HandoffDecision,
    HandoffMode,
    HandoffStatus,
    IrreversibleKind,
    SensitiveCategory,
)
from app.constants.chat import ConversationSource
from app.db.redis import redis_cache
from app.schemas.browser import BrowserTaskFrame
from app.services.browser.exceptions import BrowserRecordStale
from app.services.browser.names import conversation_of
from app.services.browser.registry import SessionRegistryEntry, handoff_key, registry_key
from app.services.browser.session import BrowserHostSession


class PendingHandoff(BaseModel):
    """A step the executor handed the user, waiting until they say they are done."""

    handoff_id: str
    category: SensitiveCategory
    mode: HandoffMode
    #: The page it was handed over on, whose site a finished sign-in is saved under.
    url: str
    #: The executor run that asked; any later run reaching the browser acts on the user's answer.
    asked_by: str | None = None
    #: The user's words so far when a subagent asked, digested; the run it reports to is their answer
    #: only once they said more. None when the executor asked: any later run is.
    said: str | None = None


class UserStep(BaseModel):
    """A step only the user could take here: a take-over handoff, or a sign-in, bot check or one-time code refused."""

    #: The page it was met on, whose site unattended runs are held from while it waits.
    url: str
    #: The executor run that met it; a later run reaching the browser is the user's answer.
    met_by: str | None = None
    #: As PendingHandoff.said.
    said: str | None = None
    #: Whether the user has yet to take it.
    waiting: bool = True


class FinalStep(BaseModel):
    """A final step as the host worded it: what it commits, its words, and its site, None in a frame the host could not name."""

    final: IrreversibleKind | None
    summary: str
    site: str | None


class StoppedStep(BaseModel):
    """The step a run stopped on for the user's approval, and the host session that refused it."""

    refusal_id: str
    session_id: str
    step: FinalStep
    #: The name of the control pressed, which finds it on the reopened page; "" when it was no press.
    label: str = ""


class CarriedApproval(BaseModel):
    """The user's approval of a step refused on a session a pause released: good once on the reopened page."""

    step: FinalStep
    #: Epoch seconds it lapses at.
    until: float
    #: The stop it was spent on, until the host says whether that step went through.
    refusal_id: str | None = None

    def lets_through(self, step: FinalStep) -> bool:
        """Whether it approves this step: the same one, before it lapses."""
        return step == self.step and time.time() < self.until


class BrowserToolCall(BaseModel):
    """One browser tool call of a run, as its wide event names it: never the page's text."""

    tool: BrowserTool
    #: How long the answer the executor read was.
    chars: int


class BrowserRun(BaseModel):
    """What one executor run did on the browser: the rules that stop a run read it."""

    #: The executor run it is; None for one with no stream.
    stream_id: str | None = None
    #: A subagent's own thread: one its caller waits for shares the caller's stream.
    subagent_thread_id: str | None = None
    #: Epoch seconds the run first drove the browser, which its time cap counts from.
    started_at: float = Field(default_factory=time.time)
    #: The run's newest browser tool calls, oldest first, for its wide event.
    tool_calls: list[BrowserToolCall] = Field(default_factory=list)
    #: What the run answers once the user's own site could not be reached; it opens nothing else.
    unreachable: str | None = None
    #: Whether the executor was told its time is nearly up.
    warned: bool = False


class BrowserRecord(BaseModel):
    """One live browser context on its host."""

    user_id: str
    #: What the chat calls it; None for the main one.
    name: str | None = None
    host: BrowserHostSession
    #: What the user asked the browser for, as browser_open said it; the history's title.
    task: str
    #: The conversation's surface, for the history and the analytics.
    source: ConversationSource | None
    #: Epoch seconds browser_open opened it at, for the run's duration.
    opened_at: float
    #: How many writes the record has had; a write is refused unless it follows the newest.
    generation: int = 0
    #: Epoch seconds its holder releases it at unless a write moves it on.
    deadline: float = 0.0
    #: Cards shown so far: the next step card's index.
    steps: int = 0
    #: Every step photo published, in order, with its caption, for the recap and the history.
    frames: list[BrowserTaskFrame] = Field(default_factory=list)
    #: What the executor run driving it now did on it; the next run starts a new tally.
    run: BrowserRun = Field(default_factory=BrowserRun)
    #: The executor task whose run drove it last, read off the busy lock; a Stop covering it closes it.
    task_id: str | None = None
    #: Page JavaScript the check found harmless, as harmless_key names it: let through unjudged again.
    harmless: list[str] = Field(default_factory=list)
    #: The names of the secrets the executor gave; their values stay in the process given them.
    secret_names: list[str] = Field(default_factory=list)
    handoff: PendingHandoff | None = None
    #: The executor's run ended waiting on the user (an ask or an approval).
    awaiting_user: bool = False
    #: The last step only the user could take here; kept once taken, so its history row frees the site.
    user_step: UserStep | None = None
    #: The step the newest run stopped on for the user's approval.
    stopped: StoppedStep | None = None
    #: An approval the user gave for a step on a session a pause released.
    carried: CarriedApproval | None = None

    def settle_handoff(self, decision: HandoffDecision) -> HandoffStatus:
        """Clear the waiting hand-off as the user decided; a sign-in they carried on from is marked held for its site.

        Saving the held sign-ins is the caller's (live.settle_handoff).
        """
        handoff = self.handoff
        if handoff is None:
            raise ValueError("No hand-off waits on the user to settle.")
        if (
            decision is HandoffDecision.CONTINUE
            and handoff.category is SensitiveCategory.CREDENTIALS
        ):
            self.host.mark_authenticated(handoff.url)
        self.handoff = None
        self.answered_by_user()
        return HANDOFF_DECISION_STATUS[decision]

    def carry_approval(self, refusal_id: str) -> StoppedStep | None:
        """Carry the user's approval of a step a pause released to the reopened page; None when it is this session's."""
        stopped = self.stopped
        if stopped is None or stopped.refusal_id != refusal_id:
            return None
        if stopped.session_id == self.host.session_id:
            return None
        self.stopped = None
        self.keep_approval(stopped.step)
        return stopped

    def keep_approval(self, step: FinalStep) -> None:
        """Let the same step through once when it is next stopped: the user approved it."""
        self.carried = CarriedApproval(
            step=step, until=time.time() + BROWSER_CARRIED_APPROVAL_SECONDS
        )

    def answered_by_user(self) -> None:
        """Mark the step only the user could take as taken: they answered, so its site waits on nothing."""
        if self.user_step is not None:
            self.user_step = self.user_step.model_copy(update={"waiting": False})

    def waiting_on_user(self) -> bool:
        """Whether the executor waits on the user's word: an ask, an approval, a handoff."""
        return self.awaiting_user or self.handoff is not None

    def window_seconds(self) -> int:
        """How long the browser waits for its next use: the user's answer, or the idle window."""
        if self.waiting_on_user():
            return BROWSER_AWAIT_USER_SECONDS
        return BROWSER_IDLE_SECONDS

    def last_used(self) -> float:
        """Epoch seconds of the browser's last write, its deadline less its window."""
        return self.deadline - self.window_seconds()


def _key(browser: str) -> str:
    return f"{BROWSER_RECORD_PREFIX}{browser}"


def _chat_key(conversation_id: str) -> str:
    return f"{BROWSER_CHAT_PREFIX}{conversation_id}"


async def note_named(browser: str) -> None:
    """List a named browser under its conversation, for as long as it can still be paused there."""
    conversation_id = conversation_of(browser)
    if browser == conversation_id:
        return
    await redis_cache.client.sadd(_chat_key(conversation_id), browser)
    await redis_cache.client.expire(_chat_key(conversation_id), BROWSER_PAUSED_SECONDS)


async def chat_browser_keys(conversation_id: str) -> list[str]:
    """Return the keys a conversation's browsers may be under, the main one first; one may hold none now."""
    named = await redis_cache.client.smembers(_chat_key(conversation_id))
    return [conversation_id, *sorted(named)]


async def chat_records(conversation_id: str) -> dict[str, BrowserRecord]:
    """Return a conversation's live browsers by key, the main one first."""
    keys = await chat_browser_keys(conversation_id)
    return {key: record for key in keys if (record := await load_record(key)) is not None}


def _user_key(user_id: str) -> str:
    return f"{BROWSER_USER_PREFIX}{user_id}"


async def save_record(browser: str, record: BrowserRecord) -> int:
    """Write record as the next generation and restart its window; return the seconds it lives.

    The record becomes the one written: its generation and deadline move on. Raises
    BrowserRecordStale when another write came first.
    """
    if record.generation == 0:
        # Before the record: a browser no Stop can find is worse than a listed one that never opened.
        await note_named(browser)
    key = _key(browser)
    window = record.window_seconds()
    written = record.model_copy(
        update={"generation": record.generation + 1, "deadline": time.time() + window}
    )
    entry = SessionRegistryEntry(
        owner=record.user_id,
        conversation_id=conversation_of(browser),
        browser=browser,
        live_ws=record.host.live_ws,
    )
    ttl = window + BROWSER_RELEASE_GRACE_SECONDS
    async with redis_cache.client.pipeline() as pipe:
        await pipe.watch(key)
        raw = await pipe.get(key)
        stored = None if raw is None else BrowserRecord.model_validate_json(raw)
        if (0 if stored is None else stored.generation) != record.generation:
            raise BrowserRecordStale(browser)
        pipe.multi()
        pipe.set(key, written.model_dump_json(), ex=ttl)
        pipe.set(registry_key(record.host.session_id), entry.model_dump_json(), ex=ttl)
        if stored is not None and stored.handoff is not None and stored.handoff != record.handoff:
            pipe.delete(handoff_key(stored.handoff.handoff_id))
        if record.handoff is not None:
            pipe.set(handoff_key(record.handoff.handoff_id), entry.model_dump_json(), ex=ttl)
        pipe.sadd(_user_key(record.user_id), browser)
        pipe.expire(_user_key(record.user_id), ttl)
        try:
            await pipe.execute()
        except WatchError as raced:
            raise BrowserRecordStale(browser) from raced
    record.generation, record.deadline = written.generation, written.deadline
    return ttl


async def load_record(browser: str) -> BrowserRecord | None:
    """Return the live browser under this key, or None when none is open.

    Read off the client itself, so a Redis failure raises: read as "no record", it
    released a healthy browser and opened a second one.
    """
    raw = await redis_cache.client.get(_key(browser))
    return None if raw is None else BrowserRecord.model_validate_json(raw)


async def take_record(browser: str) -> BrowserRecord | None:
    """Remove the record and return it, to the one caller that ends the browser; None when none is open."""
    raw = await redis_cache.client.getdel(_key(browser))
    if raw is None:
        return None
    record = BrowserRecord.model_validate_json(raw)
    await redis_cache.client.delete(registry_key(record.host.session_id))
    if record.handoff is not None:
        await redis_cache.client.delete(handoff_key(record.handoff.handoff_id))
    await redis_cache.client.srem(_user_key(record.user_id), browser)
    return record


async def user_records(user_id: str) -> dict[str, BrowserRecord]:
    """Return the user's live browsers by key, forgetting the ones whose record lapsed."""
    records: dict[str, BrowserRecord] = {}
    for browser in await redis_cache.client.smembers(_user_key(user_id)):
        record = await load_record(browser)
        if record is None:
            await redis_cache.client.srem(_user_key(user_id), browser)
        else:
            records[browser] = record
    return records
