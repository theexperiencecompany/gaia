"""A conversation's live browser as Redis holds it, so any process can reattach to it.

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

from collections.abc import Sequence
import time

from pydantic import BaseModel, Field
from redis.exceptions import WatchError

from app.constants.browser import (
    BROWSER_AWAIT_USER_SECONDS,
    BROWSER_CARRIED_APPROVAL_SECONDS,
    BROWSER_IDLE_SECONDS,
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
from app.services.browser.registry import SessionRegistryEntry, handoff_key, registry_key
from app.services.browser.session import BrowserHostSession
from app.services.browser.step_cost import stands_in


class PendingHandoff(BaseModel):
    """A step the executor handed the user, waiting until they say they are done."""

    handoff_id: str
    category: SensitiveCategory
    mode: HandoffMode
    #: The page it was handed over on, whose site a finished sign-in is saved under.
    url: str
    #: The executor run that asked; any later run reaching the browser acts on the user's answer.
    asked_by: str | None = None


class UserStep(BaseModel):
    """A step only the user could take here: a take-over handoff, or a sign-in, bot check or one-time code refused."""

    #: The page it was met on, whose site unattended runs are held from while it waits.
    url: str
    #: The executor run that met it; a later run reaching the browser is the user's answer.
    met_by: str | None = None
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


class CarriedApproval(BaseModel):
    """The user's approval of a step refused on a session a pause released: good once on the reopened page."""

    step: FinalStep
    #: Epoch seconds it lapses at.
    until: float
    #: What they agreed to pay; None for a step that costs nothing, or whose price was not known.
    total: str | None = None

    def lets_through(self, step: FinalStep, money: Sequence[str]) -> bool:
        """Whether it approves this step: the same one, at the price they agreed to, before it lapses.

        money is what the reopened page says things cost.
        """
        is_same_price = self.total is None or stands_in(self.total, [step.summary, *money])
        return step == self.step and is_same_price and time.time() < self.until


class BrowserToolCall(BaseModel):
    """One browser tool call of a run, as its wide event names it: never the page's text."""

    tool: BrowserTool
    #: How long the answer the executor read was.
    chars: int


class BrowserRun(BaseModel):
    """What one executor run did on the browser: the rules that stop a run read it."""

    #: The executor run it is; None for one with no stream.
    stream_id: str | None = None
    #: Epoch seconds the run first drove the browser, which its time cap counts from.
    started_at: float = Field(default_factory=time.time)
    #: The run's newest browser tool calls, oldest first, for its wide event.
    tool_calls: list[BrowserToolCall] = Field(default_factory=list)
    #: What the run answers once the user's own site could not be reached; it opens nothing else.
    unreachable: str | None = None


class BrowserRecord(BaseModel):
    """One conversation's live browser context on its host."""

    user_id: str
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

    def carry_approval(self, refusal_id: str, total: str | None = None) -> bool:
        """Carry the user's approval of a step a pause released to the reopened page; False when it is this session's."""
        stopped = self.stopped
        if stopped is None or stopped.refusal_id != refusal_id:
            return False
        if stopped.session_id == self.host.session_id:
            return False
        self.stopped = None
        self.carried = CarriedApproval(
            step=stopped.step,
            until=time.time() + BROWSER_CARRIED_APPROVAL_SECONDS,
            total=total,
        )
        return True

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


def _key(conversation_id: str) -> str:
    return f"{BROWSER_RECORD_PREFIX}{conversation_id}"


def _user_key(user_id: str) -> str:
    return f"{BROWSER_USER_PREFIX}{user_id}"


async def save_record(conversation_id: str, record: BrowserRecord) -> int:
    """Write record as the next generation and restart its window; return the seconds it lives.

    The record becomes the one written: its generation and deadline move on. Raises
    BrowserRecordStale when another write came first.
    """
    key = _key(conversation_id)
    window = record.window_seconds()
    written = record.model_copy(
        update={"generation": record.generation + 1, "deadline": time.time() + window}
    )
    entry = SessionRegistryEntry(
        owner=record.user_id, conversation_id=conversation_id, live_ws=record.host.live_ws
    )
    ttl = window + BROWSER_RELEASE_GRACE_SECONDS
    async with redis_cache.client.pipeline() as pipe:
        await pipe.watch(key)
        raw = await pipe.get(key)
        stored = None if raw is None else BrowserRecord.model_validate_json(raw)
        if (0 if stored is None else stored.generation) != record.generation:
            raise BrowserRecordStale(conversation_id)
        pipe.multi()
        pipe.set(key, written.model_dump_json(), ex=ttl)
        pipe.set(registry_key(record.host.session_id), entry.model_dump_json(), ex=ttl)
        if stored is not None and stored.handoff is not None and stored.handoff != record.handoff:
            pipe.delete(handoff_key(stored.handoff.handoff_id))
        if record.handoff is not None:
            pipe.set(handoff_key(record.handoff.handoff_id), entry.model_dump_json(), ex=ttl)
        pipe.sadd(_user_key(record.user_id), conversation_id)
        pipe.expire(_user_key(record.user_id), ttl)
        try:
            await pipe.execute()
        except WatchError as raced:
            raise BrowserRecordStale(conversation_id) from raced
    record.generation, record.deadline = written.generation, written.deadline
    return ttl


async def load_record(conversation_id: str) -> BrowserRecord | None:
    """Return the conversation's live browser, or None when none is open.

    Read off the client itself, so a Redis failure raises: read as "no record", it
    released a healthy browser and opened a second one.
    """
    raw = await redis_cache.client.get(_key(conversation_id))
    return None if raw is None else BrowserRecord.model_validate_json(raw)


async def take_record(conversation_id: str) -> BrowserRecord | None:
    """Remove the record and return it, to the one caller that ends the browser; None when none is open."""
    raw = await redis_cache.client.getdel(_key(conversation_id))
    if raw is None:
        return None
    record = BrowserRecord.model_validate_json(raw)
    await redis_cache.client.delete(registry_key(record.host.session_id))
    if record.handoff is not None:
        await redis_cache.client.delete(handoff_key(record.handoff.handoff_id))
    await redis_cache.client.srem(_user_key(record.user_id), conversation_id)
    return record


async def user_records(user_id: str) -> dict[str, BrowserRecord]:
    """Return the user's live browsers by conversation, forgetting the ones whose record lapsed."""
    records: dict[str, BrowserRecord] = {}
    for conversation_id in await redis_cache.client.smembers(_user_key(user_id)):
        record = await load_record(conversation_id)
        if record is None:
            await redis_cache.client.srem(_user_key(user_id), conversation_id)
        else:
            records[conversation_id] = record
    return records
