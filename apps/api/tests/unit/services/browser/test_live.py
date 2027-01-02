import asyncio
from collections import defaultdict
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import fakeredis.aioredis
import pytest
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.agents.core.background.running_registry import RunningSubagents
from app.browser_host.page_reads import PASSWORD_SET
from app.browser_host.sandbox_wire import Page
from app.browser_host.wire import FieldValue, PageLoad
from app.constants.browser import (
    BROWSER_AWAIT_USER_SECONDS,
    BROWSER_END_SUMMARY,
    BROWSER_IDLE_SECONDS,
    BROWSER_OPENING_LEASE_SECONDS,
    BROWSER_OPENING_MAX_HOLD_SECONDS,
    BROWSER_OPENING_PREFIX,
    BROWSER_OPENING_RENEW_SECONDS,
    BROWSER_OPENING_WAIT_SECONDS,
    BROWSER_PAUSED_PREFIX,
    BROWSER_PAUSED_SECONDS,
    BROWSER_QUEUE_CHECK_SECONDS,
    BROWSER_QUEUE_WAIT_SECONDS,
    BROWSER_RECORD_PREFIX,
    BROWSER_RELEASE_GRACE_SECONDS,
    BROWSER_RESUMED,
    OPENING_BUSY,
    TOO_MANY_BROWSERS,
    BrowserEnd,
    BrowserSessionStatus,
    EngineFailure,
    HandoffDecision,
    HandoffMode,
    IrreversibleKind,
    SensitiveCategory,
    UserOnlyStep,
)
from app.constants.cache import EXECUTOR_BUSY_PREFIX, RUN_STOP_PREFIX
from app.constants.chat import ConversationSource
from app.db.repositories.browser_tasks import browser_task_repository
from app.models.agent_models import RunningSubagent
from app.models.browser_task_models import BrowserTaskDocument
from app.models.conversation_log_models import WorkOutcome
from app.schemas.browser import (
    BrowserResultSnapshot,
    BrowserSecret,
    BrowserSessionSnapshot,
    BrowserTaskFrame,
)
from app.services.browser import ending, live, sinks, tasks
from app.services.browser.chat_browsers import describe_chat_browsers
from app.services.browser.ending import Ending
from app.services.browser.exceptions import (
    BrowserConcurrencyLimit,
    BrowserHostFull,
    BrowserRecordStale,
    BrowserSessionGone,
    BrowserUnavailableError,
    BrowserWaitsOnUser,
)
from app.services.browser.host_provider import chrome_host_url
from app.services.browser.live import (
    LiveBrowser,
    after_run,
    attached_browser,
    end_browser,
    open_browser,
    settle_handoff,
    update_record,
)
from app.services.browser.paused import PausedBrowser, chat_paused, save_paused, take_paused
from app.services.browser.queued import QueuedBrowser, note_queued
from app.services.browser.sandbox_runner import Answerer, CellResult, navigation_cell
from app.services.browser.session import BrowserHostSession
from app.services.browser.sinks import CardSink
from app.services.browser.store import (
    BrowserRecord,
    FinalStep,
    PendingHandoff,
    StoppedStep,
    UserStep,
    chat_records,
    load_record,
    save_record,
    take_record,
    user_records,
)
from app.services.browser.tasks import site_waiting_on_user
from app.utils.background_tasks import IfCut
from shared.py.analytics.catalog.base import ServerEvent
from shared.py.analytics.catalog.browser import BrowserTaskFinished
from shared.py.conversation_wire import ToolDataEntry
from tests._harness.waits import quiet
from tests.helpers import present
from tests.unit.services.browser.conftest import (
    FakeHostClient,
    browser_owner,
    host_session,
    live_browser,
    record,
)

_USER = "65a1b2c3d4e5f6a7b8c9d0e1"
_OWNER = browser_owner(user_id=_USER, conversation_id="c1")
_SECRET = BrowserSecret(value="hunter22", site="shop.test")
_TASK = "Buy the cart"
_FOREIGN_BROWSER = "This conversation's browser belongs to another user."


@dataclass
class _Shown:
    """Where a released browser's card went: the sink it was shown through, the card, the words."""

    sink: str
    card: BrowserResultSnapshot
    words: str


@dataclass
class _Host:
    """The browser host, the sandbox's cells and the release's seams, as the live browser reaches them."""

    opened: list[dict[str, object]] = field(default_factory=list)
    released: list[tuple[str, str, set[str]]] = field(default_factory=list)
    #: Each cell run, as (conversation, session, code).
    cells: list[tuple[str, str, str]] = field(default_factory=list)
    #: Whether each cell was kept from the user's memory folders.
    blind: list[bool] = field(default_factory=list)
    #: The error the next cell reports, as a cell whose code raised does.
    cell_error: str | None = None
    failure: EngineFailure | None = None
    probed: list[str] = field(default_factory=list)
    leases: list[tuple[str, Coroutine[object, object, None]]] = field(default_factory=list)
    shown: list[_Shown] = field(default_factory=list)
    #: Session cards shown through a sink, with the sink: what the card says the browser is doing.
    sessions: list[tuple[str, BrowserSessionSnapshot]] = field(default_factory=list)
    history: list[tuple[str, BrowserRecord, BrowserResultSnapshot]] = field(default_factory=list)
    #: Why each recorded browser was released, in history's order.
    ends: list[BrowserEnd] = field(default_factory=list)
    events: list[ServerEvent] = field(default_factory=list)
    revoked: list[str] = field(default_factory=list)
    #: The browser host's own calls (the page, its fields, its leases): the autouse leases fake.
    client: FakeHostClient = field(default_factory=FakeHostClient)

    async def open_host_session(
        self, *, user_id: str, host_url: str, start_url: str
    ) -> BrowserHostSession:
        self.opened.append({"user_id": user_id, "host_url": host_url, "start_url": start_url})
        host = host_session(f"s{len(self.opened)}")
        host.login_domains = {"shop.test", "a.test"}
        return host

    async def release_host_session(self, session: BrowserHostSession, user_id: str) -> None:
        self.released.append((session.session_id, user_id, set(session.login_domains)))

    async def run_cell(
        self,
        user_id: str,
        conversation_id: str,
        host: BrowserHostSession,
        code: str,
        answer: Answerer,
        *,
        hide_memories: bool,
    ) -> CellResult:
        self.blind.append(hide_memories)
        if not (user_id and isinstance(user_id, str) and callable(answer)):
            raise TypeError(f"a cell needs its user and an answerer, got {user_id!r}, {answer!r}")
        self.cells.append((conversation_id, host.session_id, code))
        return CellResult(
            output="", error=self.cell_error, page=Page(attached=None, tabs=[], unread=None)
        )

    async def engine_failure(self, session: BrowserHostSession) -> EngineFailure | None:
        self.probed.append(session.session_id)
        return self.failure

    def spawn(self, coro: Coroutine[object, object, None], *, name: str, if_cut: IfCut) -> None:
        assert if_cut is IfCut.ENDLESS, (
            "the lease lasts as long as the browser, so no shutdown may wait for it"
        )
        self.leases.append((name, coro))

    def sink(self, name: str) -> CardSink:
        async def show(entry: ToolDataEntry, words: str) -> None:
            if entry["data"]["kind"] == "session":
                session = BrowserSessionSnapshot.model_validate(entry["data"])
                self.sessions.append((name, session))
                return
            card = BrowserResultSnapshot.model_validate(entry["data"])
            self.shown.append(_Shown(sink=name, card=card, words=words))

        return show

    async def replay(self, session_id: str, frames: list[BrowserTaskFrame]) -> str:
        return f"https://replay.test/{session_id}/{len(frames)}"

    async def record_task(
        self,
        conversation_id: str,
        saved: BrowserRecord,
        result: BrowserResultSnapshot,
        end: BrowserEnd,
    ) -> None:
        self.history.append((conversation_id, saved, result))
        self.ends.append(end)

    def capture(self, user: object, event: ServerEvent) -> None:
        self.events.append(event)

    async def revoke(self, handoff_id: str) -> None:
        self.revoked.append(handoff_id)


class _ProcessLock:
    """DistributedLock within one process: fakeredis runs no Lua, so its lease is an asyncio lock per key."""

    def __init__(self, lock: asyncio.Lock) -> None:
        self._lock = lock

    @asynccontextmanager
    async def hold(self) -> AsyncGenerator[bool]:
        async with self._lock:
            yield True


@pytest.fixture
def host(
    monkeypatch: pytest.MonkeyPatch,
    fake_redis: fakeredis.aioredis.FakeRedis,
    leases: FakeHostClient,
) -> Iterator[_Host]:
    fake = _Host(client=leases)
    # Two reach the limit with fewer browsers than the real four; the rule is the same.
    monkeypatch.setattr(live, "BROWSER_MAX_LIVE_PER_USER", 2)
    locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
    monkeypatch.setattr(live, "DistributedLock", lambda key, **_: _ProcessLock(locks[key]))
    monkeypatch.setattr(live, "_LIVE", {})
    monkeypatch.setattr(live, "open_host_session", fake.open_host_session)
    monkeypatch.setattr(live, "release_host_session", fake.release_host_session)
    monkeypatch.setattr(live, "engine_failure", fake.engine_failure)
    monkeypatch.setattr(live, "spawn_background_task", fake.spawn)
    monkeypatch.setattr(live, "run_cell", fake.run_cell)
    monkeypatch.setattr(live, "notice_sink", lambda cid, uid: fake.sink(f"notice:{cid}:{uid}"))
    monkeypatch.setattr(sinks, "notice_sink", lambda cid, uid: fake.sink(f"notice:{cid}:{uid}"))
    monkeypatch.setattr(sinks, "work_sink", lambda cid, task: fake.sink(f"work:{cid}:{task}"))
    monkeypatch.setattr(live, "work_sink", lambda cid, task: fake.sink(f"work:{cid}:{task}"))
    monkeypatch.setattr(ending, "release_host_session", fake.release_host_session)
    monkeypatch.setattr(ending, "create_replay_link", fake.replay)
    monkeypatch.setattr(ending, "record_browser_task", fake.record_task)
    monkeypatch.setattr(ending, "capture", fake.capture)
    monkeypatch.setattr(ending, "revoke_handoff_live_code", fake.revoke)
    yield fake
    for _, lease in fake.leases:
        lease.close()


async def _free() -> None:
    """Charge nothing: the quota is not what these tests are about."""


async def _open(secrets: dict[str, BrowserSecret] | None = None) -> LiveBrowser:
    browser, _ = await open_browser(_OWNER, "https://shop.test/", _TASK, secrets or {}, _free)
    return browser


# --- opening and reattaching ------------------------------------------------------


async def test_open_browser_opens_a_context_records_it_and_holds_its_lease(host: _Host) -> None:
    browser, created = await open_browser(
        _OWNER, "https://shop.test/", _TASK, {"pw": _SECRET}, charge=_free
    )
    assert created
    assert host.opened == [
        {"user_id": _USER, "host_url": chrome_host_url(), "start_url": "https://shop.test/"}
    ]
    saved = await load_record("c1")
    assert saved is not None
    assert (saved.task, saved.generation, saved.host.login_domains) == (
        _TASK,
        1,
        {"shop.test", "a.test"},
    )
    assert browser.record == saved
    assert browser.secrets.names == ["pw"]
    assert await attached_browser(_OWNER) is browser
    [(name, _)] = host.leases
    assert name == "browser_lease"


async def test_a_second_open_reuses_the_live_browser_for_the_newest_call(host: _Host) -> None:
    first = await _open()
    caller = browser_owner(user_id=_USER, conversation_id="c1", stream_id="run-2")
    second, created = await open_browser(
        caller, "https://other.test/", "Other", {"pw": _SECRET}, charge=_free
    )
    assert second is first
    assert not created
    assert second.owner is caller
    assert len(host.opened) == 1
    assert second.secrets.names == ["pw"]


async def test_another_users_record_is_refused_and_left_alone(host: _Host) -> None:
    await save_record("c1", record(user_id="65a1b2c3d4e5f6a7b8c9d0ff"))
    with pytest.raises(BrowserUnavailableError) as refused:
        await attached_browser(_OWNER)
    assert str(refused.value) == _FOREIGN_BROWSER
    assert host.leases == []
    assert await load_record("c1") is not None


async def test_a_record_whose_context_is_gone_from_its_host_is_released_with_a_card(
    host: _Host,
) -> None:
    await save_record("c1", record("s7", _USER))
    host.failure = EngineFailure.SESSION_GONE
    assert await attached_browser(_OWNER) is None
    assert host.probed == ["s7"]
    assert await load_record("c1") is None
    assert host.leases == []
    [shown] = host.shown
    assert (shown.sink, shown.card.status) == (f"notice:c1:{_USER}", BrowserSessionStatus.FAILED)


async def test_a_record_another_process_opened_is_reattached(host: _Host) -> None:
    saved = record("s7", _USER).model_copy(update={"steps": 4})
    await save_record("c1", saved)
    browser = await attached_browser(_OWNER)
    assert browser is not None
    assert browser.host.session_id == "s7"
    assert browser.record == saved
    assert browser.secrets.names == []
    assert len(host.leases) == 1


async def test_a_newer_record_from_another_process_wins_over_this_processs_copy(
    host: _Host,
) -> None:
    """S6: a process kept its stale copy, so its step count outlived the newer record."""
    browser = await _open()
    elsewhere = record("s1", _USER).model_copy(update={"generation": browser.record.generation})
    elsewhere.steps = 9
    await save_record("c1", elsewhere)
    reattached = await attached_browser(_OWNER)
    assert reattached is not None
    assert reattached is not browser
    assert reattached.record.steps == 9
    assert live._LIVE["c1"] is reattached


async def test_a_stale_copy_never_overwrites_the_newer_records_steps_or_photos(
    host: _Host,
) -> None:
    """S6: the stale copy's touch wrote its own step count and photos over another process's."""
    browser = await _open()
    newer = (await load_record("c1")) or record()
    newer.steps, newer.frames = 5, [BrowserTaskFrame(url="5.jpg")]
    await save_record("c1", newer)
    browser.record.steps = 1
    with pytest.raises(BrowserRecordStale):
        await browser.touch()
    stored = await load_record("c1")
    assert stored is not None
    assert (stored.steps, stored.frames) == (5, [BrowserTaskFrame(url="5.jpg")])


async def test_a_live_browser_on_an_older_context_is_dropped_for_the_recorded_one(
    host: _Host,
) -> None:
    old = await _open()
    replaced = record("s9", _USER).model_copy(update={"generation": old.record.generation})
    await save_record("c1", replaced)
    browser = await attached_browser(_OWNER)
    assert browser is not None
    assert browser is not old
    assert browser.host.session_id == "s9"
    assert live._LIVE["c1"] is browser


async def test_touch_saves_the_secret_names_never_their_values_and_ends_a_wait(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    browser = live_browser()
    browser.secrets.add({"pw": _SECRET})
    browser.record.awaiting_user = True
    await browser.touch()
    raw = await fake_redis.get(f"{BROWSER_RECORD_PREFIX}c1")
    assert raw is not None and "hunter22" not in raw
    saved = await load_record("c1")
    assert saved is not None
    assert (saved.secret_names, saved.awaiting_user) == (["pw"], False)


async def test_a_tool_call_saves_its_browser_afterwards(
    monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    browser = live_browser()
    monkeypatch.setattr(live, "_LIVE", {"c1": browser})
    async with browser.in_use():
        browser.record.secret_names = ["pw"]
    saved = await load_record("c1")
    assert saved is not None and saved.secret_names == ["pw"]


async def test_a_tool_call_that_released_its_browser_never_saves_it_back(
    monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    browser = live_browser()
    monkeypatch.setattr(live, "_LIVE", {"c1": browser})
    async with browser.in_use():
        live._LIVE.pop("c1")
    assert await load_record("c1") is None


def test_each_step_card_takes_the_next_index() -> None:
    browser = live_browser()
    assert [browser.next_step(), browser.next_step()] == [1, 2]
    assert browser.record.steps == 2


async def test_only_a_newly_opened_browser_is_charged_to_the_quota(host: _Host) -> None:
    """Every browser_open used to burn the plan's browser quota, a navigation of the open browser too."""
    charged: list[str] = []

    async def charge() -> None:
        charged.append("open")

    await open_browser(_OWNER, "https://shop.test/", _TASK, {}, charge=charge)
    await open_browser(_OWNER, "https://shop.test/next", _TASK, {}, charge=charge)
    assert charged == ["open"]


async def test_a_refused_charge_opens_no_browser(host: _Host) -> None:
    class OverQuotaError(Exception):
        pass

    async def refuse() -> None:
        raise OverQuotaError

    with pytest.raises(OverQuotaError):
        await open_browser(_OWNER, "https://shop.test/", _TASK, {}, charge=refuse)
    assert await load_record(_OWNER.conversation_id) is None
    assert host.opened == []


# --- the one release path -----------------------------------------------------------


async def test_close_releases_once_with_a_completed_card_history_and_one_event(
    host: _Host,
) -> None:
    browser = await _open()
    browser.record.frames.append(BrowserTaskFrame(url="1.jpg", caption="Opened"))
    ended = await end_browser("c1", Ending(BrowserEnd.CLOSED, "Bought it"), host.sink("stream"))
    assert ended
    assert not await end_browser("c1", Ending.of(BrowserEnd.STOPPED), host.sink("stream"))
    assert await load_record("c1") is None
    assert [released[:2] for released in host.released] == [("s1", _USER)]
    assert live._LIVE == {}
    assert live._LIVE == {}
    [shown] = host.shown
    assert shown.sink == "stream"
    assert shown.card == BrowserResultSnapshot(
        session_id="s1",
        status=BrowserSessionStatus.COMPLETED,
        success=True,
        summary="Bought it",
        steps=0,
        replay_url="https://replay.test/s1/1",
    )
    [(conversation_id, saved, result)] = host.history
    assert (conversation_id, saved.task, saved.frames, result) == (
        "c1",
        _TASK,
        [BrowserTaskFrame(url="1.jpg", caption="Opened")],
        shown.card,
    )
    [event] = host.events
    assert isinstance(event, BrowserTaskFinished)
    assert (event.outcome, event.reason, event.steps) == ("completed", "closed", 0)


async def test_a_release_revokes_the_live_link_of_a_handoff_still_waiting(host: _Host) -> None:
    browser = await _open()

    def hand(saved: BrowserRecord) -> None:
        saved.handoff = PendingHandoff.model_validate(
            {"handoff_id": "s1~h", "category": "credentials", "mode": "take_over", "url": "u"}
        )

    await update_record("c1", hand)
    assert browser.record.handoff is not None
    await end_browser("c1", Ending.of(BrowserEnd.STOPPED), host.sink("notice"))
    assert host.revoked == ["s1~h"]


@pytest.mark.parametrize(
    ("ended", "end", "status"),
    [
        (WorkOutcome.FAILED, BrowserEnd.RUN_FAILED, BrowserSessionStatus.FAILED),
        (WorkOutcome.LOST, BrowserEnd.RUN_FAILED, BrowserSessionStatus.FAILED),
        (WorkOutcome.CANCELLED, BrowserEnd.STOPPED, BrowserSessionStatus.CANCELLED),
    ],
)
async def test_a_run_that_failed_or_was_stopped_releases_its_browser_into_its_works_cards(
    host: _Host, ended: WorkOutcome, end: BrowserEnd, status: BrowserSessionStatus
) -> None:
    """S9: a run that ended on an error or a Stop left its browser card on Working forever."""
    await _open()
    await after_run("c1", _USER, "task-1", ended, waits_on_user=False)
    assert await load_record("c1") is None
    [shown] = host.shown
    assert (shown.sink, shown.card.status, shown.card.summary) == (
        "work:c1:task-1",
        status,
        BROWSER_END_SUMMARY[end],
    )
    [event] = host.events
    assert isinstance(event, BrowserTaskFinished) and event.reason == end.value


async def test_a_run_with_no_logged_work_shows_its_release_as_a_notice(host: _Host) -> None:
    await _open()
    await after_run("c1", _USER, None, WorkOutcome.FAILED, waits_on_user=False)
    assert [shown.sink for shown in host.shown] == [f"notice:c1:{_USER}"]


async def test_a_run_that_ends_waiting_on_the_user_keeps_its_browser_for_their_answer(
    host: _Host,
) -> None:
    """S4: a browser waiting on an approval or an ask was released after the idle window."""
    browser = await _open()
    await after_run("c1", _USER, "task-1", WorkOutcome.DONE, waits_on_user=True)
    saved = await load_record("c1")
    assert saved is not None and saved.awaiting_user
    assert browser.record == saved
    assert host.shown == []
    assert await attached_browser(_OWNER) is browser


async def test_a_run_that_ends_waiting_on_the_user_shows_its_card_waiting_not_working(
    host: _Host,
) -> None:
    """Its card said Working under a pending approval and after an ask in chat: nothing told it the run had stopped."""
    browser = await _open()
    await after_run("c1", _USER, "task-1", WorkOutcome.DONE, waits_on_user=True)
    assert host.sessions == [
        (
            "work:c1:task-1",
            BrowserSessionSnapshot(
                task=_TASK,
                status=BrowserSessionStatus.AWAITING_USER,
                session_id=browser.host.session_id,
            ),
        )
    ]


async def test_a_run_that_just_finished_says_nothing_new_on_its_card(host: _Host) -> None:
    await _open()
    await after_run("c1", _USER, "task-1", WorkOutcome.DONE, waits_on_user=False)
    await after_run("c1", _USER, None, WorkOutcome.DONE, waits_on_user=True)
    assert host.sessions == []


async def test_a_run_that_just_finished_keeps_its_browser_for_the_idle_window(
    host: _Host,
) -> None:
    await _open()
    await after_run("c1", _USER, "task-1", WorkOutcome.DONE, waits_on_user=False)
    saved = await load_record("c1")
    assert saved is not None and not saved.awaiting_user
    assert host.shown == []


@pytest.mark.regression
async def test_a_browser_stopped_at_an_approval_waits_for_the_users_answer(host: _Host) -> None:
    """Regression: no run said an approval waits, so a filled form was closed after 15 idle minutes."""
    await _open()

    def stop(saved: BrowserRecord) -> None:
        saved.stopped = StoppedStep.model_validate(
            {
                "refusal_id": "r1",
                "session_id": "s1",
                "step": {"final": "send", "summary": "Click Send", "site": "shop.test"},
            }
        )

    await update_record("c1", stop)
    await after_run("c1", _USER, "task-1", WorkOutcome.DONE, waits_on_user=False)

    record = await load_record("c1")
    assert record is not None and record.waiting_on_user()


async def test_a_run_ending_with_no_browser_open_does_nothing(host: _Host) -> None:
    await after_run("c1", _USER, "task-1", WorkOutcome.FAILED, waits_on_user=False)
    await after_run("c1", _USER, "task-1", WorkOutcome.DONE, waits_on_user=True)
    assert host.shown == [] and host.events == []


async def test_an_update_that_lost_a_race_is_reapplied_to_the_newer_record(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _open()
    raced: list[bool] = []

    async def racing_save(conversation_id: str, saved: BrowserRecord) -> None:
        if not raced:
            # Another process writes between this update's read and its write.
            raced.append(True)
            newer = await load_record(conversation_id)
            assert newer is not None
            newer.steps = 7
            await save_record(conversation_id, newer)
        await save_record(conversation_id, saved)

    def name_a_secret(saved: BrowserRecord) -> int:
        saved.secret_names = [*saved.secret_names, "pw"]
        return len(saved.secret_names)

    monkeypatch.setattr(live, "save_record", racing_save)
    assert await update_record("c1", name_a_secret) == 1
    stored = await load_record("c1")
    assert stored is not None and (stored.steps, stored.secret_names) == (7, ["pw"])


# --- the holder's checks -------------------------------------------------------------


class _Renewals:
    """The holding process's deadline checks; the record's deadline passes once expire_after checks ran."""

    def __init__(self, redis: fakeredis.aioredis.FakeRedis) -> None:
        self.redis = redis
        self.expire_after: int | None = None
        self.beats = 0
        self.key = "c1"

    async def expire_when_due(self) -> None:
        self.beats += 1
        if self.beats == self.expire_after:
            stored = await load_record(self.key)
            assert stored is not None
            stored.deadline = time.time() - 1
            await self.redis.set(
                f"{BROWSER_RECORD_PREFIX}{self.key}", stored.model_dump_json(), keepttl=True
            )


_KEY = f"{BROWSER_RECORD_PREFIX}c1"


@pytest.fixture
def renewer(
    host: _Host, monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis
) -> _Renewals:
    fake = _Renewals(fake_redis)
    beat = live._hold_beat

    async def counted(browser: LiveBrowser) -> bool:
        held = await beat(browser)
        await fake.expire_when_due()
        return held

    monkeypatch.setattr(live, "_hold_beat", counted)
    monkeypatch.setattr(live, "BROWSER_DEADLINE_CHECK_SECONDS", 0)
    return fake


async def test_the_holder_checks_until_the_deadline_then_releases_with_a_notice(
    host: _Host, renewer: _Renewals, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S9: the idle release closed the browser and showed no card, so the chat's card said Working forever."""
    browser = await _open()
    renewer.expire_after = 2
    await live._hold(browser)
    assert renewer.beats == 3
    assert [released[:2] for released in host.released] == [("s1", _USER)]
    assert live._LIVE == {}
    [shown] = host.shown
    assert (shown.sink, shown.card.status, shown.words) == (
        f"notice:c1:{_USER}",
        BrowserSessionStatus.CANCELLED,
        BROWSER_END_SUMMARY[BrowserEnd.IDLE],
    )
    [event] = host.events
    assert isinstance(event, BrowserTaskFinished) and event.reason == "idle"


async def test_a_browser_released_elsewhere_is_only_forgotten_here(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open()
    await end_browser("c1", Ending.of(BrowserEnd.STOPPED), host.sink("elsewhere"))
    live._LIVE["c1"] = browser
    await live._hold(browser)
    assert renewer.beats == 1
    assert len(host.released) == 1
    assert live._LIVE == {}


async def test_a_context_gone_from_its_host_is_released_with_a_failed_card(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open()
    host.failure = EngineFailure.SESSION_GONE
    await live._hold(browser)
    assert await load_record("c1") is None
    assert live._LIVE == {}
    [shown] = host.shown
    assert (shown.sink, shown.card.status) == (f"notice:c1:{_USER}", BrowserSessionStatus.FAILED)
    [event] = host.events
    assert isinstance(event, BrowserTaskFinished) and event.reason == "host_gone"


async def test_a_host_that_does_not_answer_is_checked_again_never_taken_for_gone(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open()
    host.failure = EngineFailure.UNRESPONSIVE
    renewer.expire_after = 2
    await live._hold(browser)
    assert renewer.beats == 3
    assert host.ends == [BrowserEnd.IDLE]


async def test_a_browser_this_process_no_longer_holds_is_not_checked(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open()
    live._LIVE.clear()
    await live._hold(browser)
    assert renewer.beats == 0
    assert host.released == []


# --- pausing and reopening -----------------------------------------------------------


#: The step the run stopped on for the user's approval before the browser paused.
_STOPPED = StoppedStep(
    refusal_id="r1",
    session_id="s1",
    step=FinalStep(final=IrreversibleKind.PAY, summary="Click Pay", site="shop.test"),
)


def _waiting(saved: BrowserRecord) -> None:
    saved.awaiting_user = True
    saved.user_step = UserStep(url="https://accounts.shop.test/login")
    saved.secret_names = ["pw"]
    saved.stopped = _STOPPED


async def test_a_browser_waiting_on_the_user_past_its_window_is_paused_with_what_reopens_it(
    host: _Host, renewer: _Renewals
) -> None:
    """A browser waiting on the user held its Chrome context for hours, then closed losing the form."""
    browser = await _open({"pw": _SECRET})
    await update_record("c1", _waiting)
    host.client.url = "https://shop.test/apply"
    host.client.fields = [
        FieldValue(label="Full name", value="Ada"),
        FieldValue(label="Password", value=PASSWORD_SET),
    ]
    renewer.expire_after = 1
    await live._hold(browser)
    assert await load_record("c1") is None
    assert [released[:2] for released in host.released] == [("s1", _USER)]
    [shown] = host.shown
    assert (shown.sink, shown.card.status, shown.words) == (
        f"notice:c1:{_USER}",
        BrowserSessionStatus.CANCELLED,
        BROWSER_END_SUMMARY[BrowserEnd.PAUSED],
    )
    [event] = host.events
    assert isinstance(event, BrowserTaskFinished)
    assert (event.outcome, event.reason) == ("paused", "paused")
    assert host.ends == [BrowserEnd.PAUSED]
    paused = await take_paused("c1")
    assert paused == PausedBrowser(
        user_id=_USER,
        task=_TASK,
        source=None,
        url="https://shop.test/apply",
        fields=[
            FieldValue(label="Full name", value="Ada"),
            FieldValue(label="Password", value=PASSWORD_SET),
        ],
        secret_names=["pw"],
        user_step=UserStep(url="https://accounts.shop.test/login"),
        stopped=_STOPPED,
    )


async def test_a_browser_paused_on_a_hand_off_remembers_which(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open()
    browser.record.handoff = PendingHandoff(
        handoff_id="h1",
        category=SensitiveCategory.CREDENTIALS,
        mode=HandoffMode.TAKE_OVER,
        url="https://shop.test/login",
    )
    await browser.touch()
    renewer.expire_after = 1

    await live._hold(browser)

    paused = await take_paused("c1")
    assert paused is not None and paused.handoff_id == "h1"


async def test_a_browser_paused_before_its_page_had_an_address_keeps_none(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open()
    await update_record("c1", _waiting)
    host.client.url = None
    renewer.expire_after = 1

    await live._hold(browser)

    paused = await take_paused("c1")
    assert paused is not None
    assert paused.url == ""


async def test_an_idle_browser_past_its_window_is_closed_and_not_kept(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open()
    renewer.expire_after = 1
    await live._hold(browser)
    assert host.shown[0].words == BROWSER_END_SUMMARY[BrowserEnd.IDLE]
    assert await take_paused("c1") is None


async def test_what_was_typed_is_never_put_back_on_another_site(host: _Host) -> None:
    """A page that needs a sign-in again can send the reopened browser to a site the user never typed it on."""
    await save_paused(
        "c1",
        PausedBrowser(
            user_id=_USER,
            task=_TASK,
            source=None,
            url="https://shop.test/apply",
            fields=[FieldValue(label="Email", value="ada@example.com")],
        ),
    )
    host.client.loads = [PageLoad(url="https://login.other.test/", error_code="", status=200)]

    browser = await attached_browser(_OWNER)

    assert host.client.restored == []
    assert browser is not None and "ada@example.com" not in (browser.resume_note or "")


@pytest.mark.regression
async def test_a_browser_paused_on_a_sign_in_page_reopens_though_its_load_cannot_be_watched(
    host: _Host,
) -> None:
    """The gate refuses page JavaScript beside a password field, the load wait's too: no sign-in page ever reopened."""
    login = "https://shop.test/login"
    await save_paused("c1", PausedBrowser(user_id=_USER, task=_TASK, source=None, url=login))
    host.client.loads = [PageLoad(url=login, error_code="", status=200)]
    host.cell_error = "Refused: Run page JavaScript on a page with a password field"

    browser = await attached_browser(_OWNER)

    assert browser is not None and login in (browser.resume_note or "")
    assert host.released == []


async def test_the_next_browser_tool_reopens_a_paused_browser_where_it_was(host: _Host) -> None:
    await save_paused(
        "c1",
        PausedBrowser(
            user_id=_USER,
            task=_TASK,
            source=None,
            url="https://shop.test/apply",
            fields=[
                FieldValue(label="Full name", value="Ada"),
                FieldValue(label="Password", value=PASSWORD_SET),
            ],
            secret_names=["pw"],
            user_step=UserStep(url="https://accounts.shop.test/login"),
            stopped=_STOPPED,
        ),
    )
    host.client.loads = [PageLoad(url="https://shop.test/apply", error_code="", status=200)]
    browser = await attached_browser(_OWNER)
    assert browser is not None
    # The stop it waited on is kept, so the user's approval of it carries to the reopened page.
    assert browser.record.stopped == _STOPPED
    # Reopened, it still names the step it waited on, so its release frees that site.
    assert browser.record.user_step == UserStep(url="https://accounts.shop.test/login")
    assert host.opened[0]["start_url"] == "https://shop.test/apply"
    assert host.cells == [("c1", "s1", navigation_cell("https://shop.test/apply"))]
    assert host.client.restored == [FieldValue(label="Full name", value="Ada")]
    assert browser.record.secret_names == ["pw"]
    told = browser.take_resume_note()
    assert told is not None
    assert "reopened on https://shop.test/apply" in told and "Full name = Ada" in told
    assert "password again" in told
    assert browser.take_resume_note() is None
    assert await take_paused("c1") is None
    assert await load_record("c1") is not None


async def test_an_unattended_run_leaves_a_browser_paused_on_a_sign_in_paused(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#2099: a scheduled rerun reopened the browser paused on the sign-in the user never did."""
    blocked = AsyncMock(return_value="shopify.com")
    monkeypatch.setattr(live, "site_waiting_on_user", blocked)
    paused = PausedBrowser(
        user_id=_USER,
        task=_TASK,
        source=None,
        url="https://accounts.shopify.com/login",
        user_step=UserStep(url="https://accounts.shopify.com/login"),
    )
    await save_paused("c1", paused)
    rerun = replace(_OWNER, stream_id="run-2", unattended=True)

    with pytest.raises(BrowserWaitsOnUser, match=r"shopify\.com"):
        await attached_browser(rerun)

    blocked.assert_awaited_once_with(_USER, "https://accounts.shopify.com/login", "run-2")
    assert host.opened == []
    assert await take_paused("c1") == paused


async def test_right_after_the_user_answers_a_reopened_browser_its_site_is_no_longer_held(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The paused browser's history row still said it waited, though the user's reply had reopened it."""
    left_waiting = BrowserTaskDocument(
        user_id=_USER,
        conversation_id="c1",
        task=_TASK,
        status=BrowserSessionStatus.CANCELLED,
        success=False,
        session_id="s0",
        end=BrowserEnd.PAUSED,
        handoff_domain="shopify.com",
        user_step_waiting=True,
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    monkeypatch.setattr(
        browser_task_repository, "latest_handoff_on", AsyncMock(return_value=left_waiting)
    )
    monkeypatch.setattr(tasks, "last_login_saved_on", AsyncMock(return_value=None))
    sign_in = UserStep(url="https://accounts.shopify.com/login", met_by="run-1")
    await save_paused(
        "c1",
        PausedBrowser(user_id=_USER, task=_TASK, source=None, url=sign_in.url, user_step=sign_in),
    )
    assert await site_waiting_on_user(_USER, "https://shopify.com/cart", "run-9") == "shopify.com"

    # The user's reply starts a run whose first call reopens the browser: they took the step.
    answered = await attached_browser(replace(_OWNER, stream_id="run-2"))
    assert answered is not None
    await answered.touch()

    assert await site_waiting_on_user(_USER, "https://shopify.com/cart", "run-9") is None


async def test_another_users_paused_browser_is_refused(host: _Host) -> None:
    await save_paused(
        "c1",
        PausedBrowser(
            user_id="65a1b2c3d4e5f6a7b8c9d0ff", task=_TASK, source=None, url="https://shop.test/"
        ),
    )
    with pytest.raises(BrowserUnavailableError) as refused:
        await attached_browser(_OWNER)
    assert str(refused.value) == _FOREIGN_BROWSER
    assert host.opened == []


# --- at most two live browsers per user --------------------------------------------


async def _elsewhere(conversation_id: str, session_id: str) -> None:
    await save_record(conversation_id, record(session_id, _USER))


async def test_a_third_browser_closes_the_users_oldest_idle_one(
    host: _Host, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    """A user could hold any number of Chrome contexts at once."""
    await _elsewhere("c-busy", "s-busy")
    await _elsewhere("c-old", "s-old")
    await _elsewhere("c-new", "s-new")
    # The oldest of all, but its executor run holds the conversation: it is being driven.
    await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}c-busy", "stream:task")

    await _open()

    assert await load_record("c-old") is None
    assert await load_record("c-busy") is not None
    assert await load_record("c-new") is not None
    assert [(s.sink, s.words) for s in host.shown] == [
        (f"notice:c-old:{_USER}", BROWSER_END_SUMMARY[BrowserEnd.CAPPED])
    ]
    assert await load_record("c1") is not None


async def test_with_two_browsers_both_busy_a_third_is_refused(
    host: _Host, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    for conversation_id in ("c2", "c3"):
        await _elsewhere(conversation_id, f"s-{conversation_id}")
        await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}{conversation_id}", "stream:task")

    with pytest.raises(BrowserConcurrencyLimit) as refused:
        await _open()

    assert str(refused.value) == TOO_MANY_BROWSERS.format(limit=2)
    assert host.opened == []
    assert host.shown == []


async def test_one_other_browser_leaves_room_for_a_second(host: _Host) -> None:
    await _elsewhere("c2", "s-c2")
    await _open()
    assert await load_record("c2") is not None
    assert host.shown == []


# --- a named browser waits its turn -----------------------------------------------


class _Turn:
    """Time passing for a waiting browser: each look at the queue is recorded, and may change something."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, *changes: Callable[[], Awaitable[object]]
    ) -> None:
        self.changes = list(changes)
        self.seen: list[str] = []
        self.now = 0.0
        clock = SimpleNamespace(time=time.time, monotonic=lambda: self.now)
        monkeypatch.setattr(live, "time", clock)
        monkeypatch.setattr(live, "BROWSER_QUEUE_CHECK_SECONDS", 0)
        monkeypatch.setattr(live, "note_queued", self.looked)

    async def looked(self, browser: str, queued: QueuedBrowser) -> None:
        await note_queued(browser, queued)
        self.now += BROWSER_QUEUE_CHECK_SECONDS
        self.seen.append(await describe_chat_browsers("c1"))
        if self.changes:
            await self.changes.pop(0)()


_QUEUED_LINE = f'- "Fifth": {_TASK} | queued: it opens by itself when another browser is done'


async def _all_places_taken(fake_redis: fakeredis.aioredis.FakeRedis) -> None:
    for conversation_id in ("c2", "c3"):
        await _elsewhere(conversation_id, f"s-{conversation_id}")
        await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}{conversation_id}", "stream:task")


async def test_a_named_browser_waits_listed_as_queued_and_opens_when_a_place_is_free(
    host: _Host, fake_redis: fakeredis.aioredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fifth form was refused, and GAIA had to remember to start it again."""
    await _all_places_taken(fake_redis)
    turn = _Turn(monkeypatch, _still_busy, lambda: fake_redis.delete(f"{EXECUTOR_BUSY_PREFIX}c2"))

    opened = await _open_named("Fifth")

    assert opened.record.name == "Fifth"
    assert [_QUEUED_LINE in seen for seen in turn.seen] == [True, True]
    assert "queued" not in await describe_chat_browsers("c1")


async def _still_busy() -> None:
    """Nothing changes."""


async def test_a_queued_browser_is_listed_without_a_secret_its_task_spells_out(
    host: _Host, fake_redis: fakeredis.aioredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _all_places_taken(fake_redis)
    turn = _Turn(monkeypatch, lambda: fake_redis.delete(f"{EXECUTOR_BUSY_PREFIX}c2"))
    owner = replace(_OWNER, browser="Fifth", stream_id=_WORKER, worker=True)

    await open_browser(owner, "https://shop.test/", "Sign in with hunter22", {"pw": _SECRET}, _free)

    [seen] = turn.seen
    assert '"Fifth": Sign in with ' in seen and "hunter22" not in seen


async def test_a_queued_browser_gives_up_when_no_place_comes_free(
    host: _Host, fake_redis: fakeredis.aioredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _all_places_taken(fake_redis)
    turn = _Turn(monkeypatch)

    with pytest.raises(BrowserConcurrencyLimit):
        await _open_named("Fifth")

    assert turn.now == BROWSER_QUEUE_WAIT_SECONDS
    assert "queued" not in await describe_chat_browsers("c1")


async def test_a_queued_browser_never_opens_for_a_run_told_to_stop(
    host: _Host, fake_redis: fakeredis.aioredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _all_places_taken(fake_redis)
    turn = _Turn(monkeypatch, lambda: fake_redis.set(f"{RUN_STOP_PREFIX}{_WORKER}", "1"))

    with pytest.raises(BrowserConcurrencyLimit):
        await _open_named("Fifth")

    assert len(turn.seen) == 1
    assert host.opened == []


async def test_a_full_host_gives_the_place_of_a_form_waiting_for_review_to_the_next_one(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two filled forms would hold a small host for good, as the user is asked once all are filled."""
    await _open_named("First")
    opens = live.open_host_session

    async def full_until_released(**session: str) -> BrowserHostSession:
        if not host.released:
            raise BrowserHostFull("full")
        return await opens(**session)

    monkeypatch.setattr(live, "open_host_session", full_until_released)
    _Turn(monkeypatch)

    await _open_named("Second", stream_id="worker-2")

    assert [r.name for r in (await chat_records("c1")).values()] == ["Second"]
    assert [p.name for p in (await chat_paused("c1")).values()] == ["First"]


async def test_the_main_browser_is_refused_by_a_full_host_at_once(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "open_host_session", AsyncMock(side_effect=BrowserHostFull("full")))
    turn = _Turn(monkeypatch)

    with pytest.raises(BrowserHostFull):
        await _open()

    assert turn.seen == []


# --- secrets kept out of what is stored and said --------------------------------------

_API_KEY = BrowserSecret(value="sk-live-9f3a", site="shop.test")


async def test_a_task_spelling_out_a_secret_is_stored_redacted(host: _Host) -> None:
    """B11: record.task kept a secret the task spelled out, in Redis, the pause and the history."""
    await open_browser(
        _OWNER, "https://shop.test/", "Sign in with sk-live-9f3a", {"key": _API_KEY}, _free
    )
    saved = await load_record("c1")
    assert saved is not None
    assert "sk-live-9f3a" not in saved.task and saved.task.startswith("Sign in with ")


async def test_a_paused_browser_keeps_no_secret_typed_into_a_plain_field(
    host: _Host, renewer: _Renewals
) -> None:
    """B5: the pause kept a secret typed into a text field in Redis for a day."""
    browser, _ = await open_browser(
        _OWNER, "https://shop.test/", _TASK, {"key": _API_KEY, "pw": _SECRET}, _free
    )
    await update_record("c1", _waiting)
    host.client.fields = [
        FieldValue(label="API key", value="sk-live-9f3a"),
        FieldValue(label="Full name", value="Ada"),
    ]
    renewer.expire_after = 1
    await live._hold(browser)
    paused = await take_paused("c1")
    assert paused is not None
    assert paused.fields == [
        FieldValue(label="API key", value=PASSWORD_SET),
        FieldValue(label="Full name", value="Ada"),
    ]


async def test_a_browser_reattached_without_its_secrets_pauses_with_every_value_withheld(
    host: _Host, renewer: _Renewals
) -> None:
    """A1: a process that reattached held no secret values, so the pause kept a typed one in Redis."""
    await open_browser(_OWNER, "https://shop.test/", _TASK, {"key": _API_KEY}, _free)
    await update_record("c1", _waiting)
    live._LIVE.clear()
    reattached = await attached_browser(_OWNER)
    assert reattached is not None and reattached.secrets.names == []
    host.client.fields = [
        FieldValue(label="API key", value="sk-live-9f3a"),
        FieldValue(label="Note", value=""),
    ]
    renewer.expire_after = 1
    await live._hold(reattached)
    paused = await take_paused("c1")
    assert paused is not None
    assert paused.fields == [
        FieldValue(label="API key", value=PASSWORD_SET),
        FieldValue(label="Note", value=""),
    ]


async def test_a_reopened_browser_never_tells_the_executor_a_secret_value(host: _Host) -> None:
    """B5: BROWSER_RESUMED listed a secret's value in plain text in the tool result."""
    await save_paused(
        "c1",
        PausedBrowser(
            user_id=_USER,
            task=_TASK,
            source=None,
            url="https://shop.test/apply",
            fields=[FieldValue(label="API key", value="sk-live-9f3a")],
        ),
    )
    browser, _ = await open_browser(_OWNER, "https://shop.test/", _TASK, {"key": _API_KEY}, _free)
    told = browser.take_resume_note()
    assert told is not None
    assert "sk-live-9f3a" not in told
    assert "API key = <secret>key</secret>" in told


# --- pausing in order, and reopening that fails ----------------------------------------


async def test_the_pause_is_saved_before_the_record_is_taken(
    host: _Host,
    renewer: _Renewals,
    monkeypatch: pytest.MonkeyPatch,
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    """B12: a reply landing mid-release found neither record nor pause and opened a fresh browser."""
    browser = await _open()
    await update_record("c1", _waiting)
    paused_when_taken: list[int] = []
    take = take_record

    async def taking(conversation_id: str) -> BrowserRecord | None:
        paused_when_taken.append(await fake_redis.exists(f"{BROWSER_PAUSED_PREFIX}c1"))
        return await take(conversation_id)

    monkeypatch.setattr(live, "take_record", taking)
    renewer.expire_after = 1
    await live._hold(browser)
    assert paused_when_taken == [1]
    assert await take_paused("c1") is not None


async def test_a_pause_whose_browser_was_released_elsewhere_keeps_nothing(host: _Host) -> None:
    await _open()
    stored = await load_record("c1")
    assert stored is not None
    await end_browser("c1", Ending.of(BrowserEnd.STOPPED), host.sink("elsewhere"))
    await live.pause_browser("c1", stored, Ending.of(BrowserEnd.PAUSED), host.sink("elsewhere"))
    assert await take_paused("c1") is None


@pytest.mark.parametrize(
    ("load", "cell_error", "why"),
    [
        (
            PageLoad(url="chrome-error://chromewebdata/", error_code="ERR_NAME_NOT", status=0),
            None,
            "ERR_NAME_NOT",
        ),
        (PageLoad(url="https://shop.test/apply", error_code="", status=503), None, "HTTP 503"),
        # The navigation itself failed, so the new browser never left its blank page.
        (PageLoad(url="about:blank", error_code="", status=0), "no such tab", "no such tab"),
    ],
)
async def test_a_reopen_that_fails_keeps_the_pause_and_ends_the_new_browser(
    host: _Host, load: PageLoad, cell_error: str | None, why: str
) -> None:
    """B9: a failed reopen lost the pause and left a blank context holding a cap slot."""
    paused = PausedBrowser(user_id=_USER, task=_TASK, source=None, url="https://shop.test/apply")
    await save_paused("c1", paused)
    host.client.loads = [load]
    host.cell_error = cell_error
    with pytest.raises(BrowserUnavailableError, match=f"Could not reopen .*{why}"):
        await attached_browser(_OWNER)
    assert await take_paused("c1") == paused
    assert await load_record("c1") is None
    assert [released[:2] for released in host.released] == [("s1", _USER)]
    assert live._LIVE == {}


async def test_a_redis_error_in_a_lease_beat_is_tried_again_at_the_next(
    host: _Host, renewer: _Renewals, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B10: one Redis timeout ended the renewer, the lease ran out, and the host dropped the page."""
    browser = await _open()
    load = load_record
    blips = [RedisTimeoutError("blip")]

    async def flaky(conversation_id: str) -> BrowserRecord | None:
        if blips:
            raise blips.pop()
        return await load(conversation_id)

    monkeypatch.setattr(live, "load_record", flaky)
    renewer.expire_after = 1
    await live._hold(browser)
    assert renewer.beats == 2
    assert [released[0] for released in host.released] == ["s1"]


# --- the cap and a browser waiting on the user -----------------------------------------


async def _waiting_elsewhere(conversation_id: str, session_id: str) -> None:
    waiting = record(session_id, _USER)
    waiting.awaiting_user = True
    await save_record(conversation_id, waiting)


async def test_a_browser_paused_under_a_working_run_shows_that_runs_own_ending(
    host: _Host,
) -> None:
    """Prod run fbc00d39: the time cap closed a half-filled form for good."""
    browser = await _open({"pw": _SECRET})
    host.client.url = "https://shop.test/apply"
    host.client.fields = [
        FieldValue(label="Full name", value="Ada"),
        FieldValue(label="Token", value=_SECRET.value),
    ]
    # Another process wrote the record last; this one still holds the secret to keep out.
    stored = present(await load_record("c1"))
    await save_record("c1", stored)

    stopped = Ending(BrowserEnd.OUT_OF_TIME, "I stopped after 45 minutes.")
    await live.pause_browser("c1", stored, stopped, host.sink("stream"))

    assert [(s.sink, s.words) for s in host.shown] == [("stream", stopped.summary)]
    assert host.ends == [BrowserEnd.OUT_OF_TIME]
    paused = present(await take_paused("c1"))
    assert paused.url == "https://shop.test/apply"
    assert paused.fields == [
        FieldValue(label="Full name", value="Ada"),
        FieldValue(label="Token", value=PASSWORD_SET),
    ]
    assert browser.host.session_id in [released[0] for released in host.released]


async def test_a_browser_opened_after_closing_one_in_the_same_run_starts_with_its_full_time(
    host: _Host,
) -> None:
    """The time check offers a new browser as fresh time, so its clock must not carry over."""
    first = await _open()
    first.this_run().started_at = 0.0
    first.this_run().warned = True
    await first.touch()
    await end_browser("c1", Ending(BrowserEnd.CLOSED, "Sent form 1"), host.sink("stream"))

    second = await _open()

    assert second.owner.stream_id == first.owner.stream_id
    assert second.this_run().started_at > 0.0
    assert not second.this_run().warned


async def test_the_cap_closes_an_idle_browser_before_one_waiting_on_the_user(
    host: _Host,
) -> None:
    """B7: the cap ended the oldest idle browser even when it held a form waiting on an approval."""
    await _waiting_elsewhere("c-wait", "s-wait")
    await _elsewhere("c-idle", "s-idle")
    await _open()
    assert await load_record("c-wait") is not None
    assert await load_record("c-idle") is None


async def test_the_cap_pauses_a_browser_waiting_on_the_user_rather_than_ending_it(
    host: _Host,
) -> None:
    """B7: a waiting browser the cap had to free was ended as capped, its filled form lost."""
    await _waiting_elsewhere("c-a", "s-a")
    await _waiting_elsewhere("c-b", "s-b")
    await _open()
    assert await load_record("c-a") is None
    paused = await take_paused("c-a")
    assert paused is not None and paused.url == "https://shop.test/cart"
    assert [(s.sink, s.words) for s in host.shown] == [
        (f"notice:c-a:{_USER}", BROWSER_END_SUMMARY[BrowserEnd.PAUSED])
    ]
    assert await load_record("c-b") is not None


async def test_two_chats_opening_at_once_never_exceed_the_cap(
    host: _Host, monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    """B14: two chats opening at once both saw one browser and both opened, giving three."""
    await _elsewhere("c2", "s-c2")
    for conversation_id in ("c1", "c2", "c3"):
        await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}{conversation_id}", "stream:task")
    opened = host.open_host_session

    async def slow(*, user_id: str, host_url: str, start_url: str) -> BrowserHostSession:
        await quiet()
        return await opened(user_id=user_id, host_url=host_url, start_url=start_url)

    monkeypatch.setattr(live, "open_host_session", slow)
    owners = [browser_owner(user_id=_USER, conversation_id=cid) for cid in ("c1", "c3")]
    results = await asyncio.gather(
        *(open_browser(owner, "https://shop.test/", _TASK, {}, _free) for owner in owners),
        return_exceptions=True,
    )
    assert len(await user_records(_USER)) == 2
    assert sum(isinstance(result, BrowserConcurrencyLimit) for result in results) == 1


# --- what a mutation of the live browser's seams would change --------------------------


async def test_the_lease_a_new_browser_spawns_holds_that_browser(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open()
    renewer.expire_after = 1
    [(_, lease)] = host.leases
    await lease
    assert renewer.beats == 2
    assert await load_record("c1") is None
    assert live._LIVE.get("c1") is not browser


async def test_the_opening_lock_is_the_users_own_and_bounded(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[tuple[str, dict[str, object]]] = []

    def lock(key: str, **limits: object) -> _ProcessLock:
        made.append((key, limits))
        return _ProcessLock(asyncio.Lock())

    monkeypatch.setattr(live, "DistributedLock", lock)
    await _open()
    assert made == [
        (
            f"{BROWSER_OPENING_PREFIX}{_USER}",
            {
                "lease_seconds": BROWSER_OPENING_LEASE_SECONDS,
                "acquire_timeout_seconds": BROWSER_OPENING_WAIT_SECONDS,
                "renew_seconds": BROWSER_OPENING_RENEW_SECONDS,
                "max_hold_seconds": BROWSER_OPENING_MAX_HOLD_SECONDS,
            },
        )
    ]


async def test_an_open_refused_the_opening_lock_says_another_is_still_opening(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Taken:
        @asynccontextmanager
        async def hold(self) -> AsyncGenerator[bool]:
            yield False

    monkeypatch.setattr(live, "DistributedLock", lambda key, **_: Taken())
    with pytest.raises(BrowserUnavailableError) as refused:
        await _open()
    assert str(refused.value) == OPENING_BUSY
    assert host.opened == []


async def test_a_new_browser_records_where_its_conversation_lives(host: _Host) -> None:
    owner = browser_owner(user_id=_USER, conversation_id="c1", source=ConversationSource.WEB)
    await open_browser(owner, "https://shop.test/", _TASK, {}, _free)
    saved = await load_record("c1")
    assert saved is not None and saved.source is ConversationSource.WEB


async def test_the_cap_pausing_a_browser_this_process_holds_keeps_its_secrets_out_of_the_pause(
    host: _Host, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    owner = browser_owner(user_id=_USER, conversation_id="c-a")
    secrets = {"key": _API_KEY, "pw": _SECRET}
    await open_browser(owner, "https://shop.test/", _TASK, secrets, _free)
    await update_record("c-a", _waiting)
    host.client.fields = [
        FieldValue(label="API key", value="sk-live-9f3a"),
        FieldValue(label="Full name", value="Ada"),
    ]
    await _elsewhere("c-b", "s-b")
    await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}c-b", "stream:task")

    await _open()

    paused = await take_paused("c-a")
    assert paused is not None
    # Holding every secret it was given, it withholds only the one typed: the name stays.
    assert paused.fields == [
        FieldValue(label="API key", value=PASSWORD_SET),
        FieldValue(label="Full name", value="Ada"),
    ]


async def test_the_cap_pausing_another_processs_browser_trusts_no_secrets_it_cannot_vouch_for(
    host: _Host, monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    owner = browser_owner(user_id=_USER, conversation_id="c-a")
    old, _ = await open_browser(owner, "https://shop.test/", _TASK, {"key": _API_KEY}, _free)
    newer = record("s9", _USER).model_copy(update={"generation": old.record.generation})
    newer.awaiting_user = True
    await save_record("c-a", newer)
    await _elsewhere("c-b", "s-b")
    await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}c-b", "stream:task")
    host.client.fields = [FieldValue(label="API key", value="sk-live-9f3a")]

    await _open()

    paused = await take_paused("c-a")
    assert paused is not None
    assert paused.fields == [FieldValue(label="API key", value="sk-live-9f3a")]


async def test_a_reopened_browser_lists_each_field_and_asks_for_no_password_when_none_was_kept(
    host: _Host,
) -> None:
    await save_paused(
        "c1",
        PausedBrowser(
            user_id=_USER,
            task=_TASK,
            source=None,
            url="https://shop.test/apply",
            fields=[
                FieldValue(label="Full name", value="Ada"),
                FieldValue(label="City", value="Pune"),
            ],
        ),
    )
    host.client.loads = [PageLoad(url="https://shop.test/apply", error_code="", status=200)]
    browser = await attached_browser(_OWNER)
    assert browser is not None
    assert browser.take_resume_note() == BROWSER_RESUMED.format(
        url="https://shop.test/apply", filled="Full name = Ada; City = Pune"
    )


async def test_an_update_that_keeps_losing_the_race_gives_up_naming_the_conversation(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _open()

    async def always_stale(conversation_id: str, saved: BrowserRecord) -> None:
        raise BrowserRecordStale(conversation_id)

    monkeypatch.setattr(live, "save_record", always_stale)
    with pytest.raises(BrowserRecordStale) as gave_up:
        await update_record("c1", lambda saved: None)
    assert gave_up.value.conversation_id == "c1"


async def test_settling_a_handoff_saves_the_sign_ins_of_the_users_browser(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser = await _open()

    def hand(saved: BrowserRecord) -> None:
        saved.handoff = PendingHandoff.model_validate(
            {"handoff_id": "s1~h", "category": "payment", "mode": "reply", "url": "u"}
        )

    await update_record("c1", hand)
    saved_logins = AsyncMock()
    monkeypatch.setattr(live, "save_open_logins", saved_logins)

    await settle_handoff("c1", "s1~h", HandoffDecision.CONTINUE, with_note=False)

    saved_logins.assert_awaited_once_with(browser.host, _USER)


async def test_a_release_waits_for_the_card_still_publishing(host: _Host) -> None:
    browser = await _open()
    published: list[str] = []

    async def publishing() -> None:
        await quiet()
        published.append("card")

    browser.card_publish = asyncio.create_task(publishing())
    await end_browser("c1", Ending.of(BrowserEnd.STOPPED), host.sink("notice"))
    assert published == ["card"]


async def test_a_beat_for_a_browser_released_elsewhere_reports_it_is_done(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open()
    await take_record("c1")
    assert await live._hold_beat(browser) is False


async def test_a_beat_past_the_deadline_releases_the_browser_and_reports_it_is_done(
    host: _Host, renewer: _Renewals, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    browser = await _open()
    stored = await load_record("c1")
    assert stored is not None
    stored.deadline = time.time() - 1
    await fake_redis.set(_KEY, stored.model_dump_json(), keepttl=True)
    assert await live._hold_beat(browser) is False
    assert host.probed == []


async def test_a_beat_at_the_exact_deadline_releases_the_browser(
    host: _Host, renewer: _Renewals, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser = await _open()
    stored = await load_record("c1")
    assert stored is not None
    monkeypatch.setattr(live, "time", SimpleNamespace(time=lambda: stored.deadline))
    assert await live._hold_beat(browser) is False
    assert host.probed == []
    assert await load_record("c1") is None


async def test_a_beat_for_a_context_gone_from_its_host_reports_it_is_done(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open()
    host.failure = EngineFailure.SESSION_GONE
    assert await live._hold_beat(browser) is False


async def test_a_beat_for_a_context_its_host_still_serves_reports_the_browser_still_held(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open()
    assert await live._hold_beat(browser) is True
    assert host.probed == ["s1"]


async def test_a_pause_whose_page_cannot_be_read_releases_the_browser_as_gone_from_its_host(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _open()
    stored = await load_record("c1")
    assert stored is not None

    host.client.gone.add("s1")
    with pytest.raises(BrowserSessionGone):
        await live.pause_browser("c1", stored, Ending.of(BrowserEnd.PAUSED), host.sink("elsewhere"))

    assert await load_record("c1") is None
    assert await take_paused("c1") is None
    assert host.ends == [BrowserEnd.HOST_GONE]
    [shown] = host.shown
    assert shown.sink == f"notice:c1:{_USER}"


async def test_a_pause_keeps_where_the_conversation_lives(host: _Host, renewer: _Renewals) -> None:
    owner = browser_owner(user_id=_USER, conversation_id="c1", source=ConversationSource.WEB)
    browser, _ = await open_browser(owner, "https://shop.test/", _TASK, {}, _free)
    await update_record("c1", _waiting)
    renewer.expire_after = 1
    await live._hold(browser)
    paused = await take_paused("c1")
    assert paused is not None and paused.source is ConversationSource.WEB


async def test_a_pause_is_kept_for_a_day_and_then_forgotten(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await save_paused(
        "c1", PausedBrowser(user_id=_USER, task=_TASK, source=None, url="https://shop.test/")
    )
    assert 0 < await fake_redis.ttl(f"{BROWSER_PAUSED_PREFIX}c1") <= BROWSER_PAUSED_SECONDS


async def test_a_tool_call_records_the_task_whose_run_drives_the_browser(
    host: _Host, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    """B1: a Stop could not tell which task's browser it was, so a cancel closed another task's."""
    owner = replace(_OWNER, stream_id="stream-1")
    browser, _ = await open_browser(owner, "https://shop.test/", _TASK, {}, _free)
    await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}c1", "stream-1:task-1")
    async with browser.in_use():
        pass
    saved = await load_record("c1")
    assert saved is not None and saved.task_id == "task-1"

    await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}c1", "stream-2:task-2")
    async with browser.in_use():
        pass
    saved = await load_record("c1")
    assert saved is not None and saved.task_id is None


async def test_every_write_holds_the_host_context_as_long_as_the_record_lives(
    host: _Host, leases: FakeHostClient
) -> None:
    """A deploy left a waiting browser's context on a 90 s lease nobody renewed, though its record promised 30 minutes."""
    await _open()
    await update_record("c1", _waiting)
    assert leases.renewals == [
        ("s1", "http://host", BROWSER_IDLE_SECONDS + BROWSER_RELEASE_GRACE_SECONDS),
        ("s1", "http://host", BROWSER_AWAIT_USER_SECONDS + BROWSER_RELEASE_GRACE_SECONDS),
    ]


@pytest.mark.parametrize("off", [True, False])
async def test_a_reopened_browser_is_kept_from_the_memory_folders_as_its_owner_is(
    host: _Host, off: bool
) -> None:
    url = "https://shop.test/apply"
    await save_paused("c1", PausedBrowser(user_id=_USER, task=_TASK, source=None, url=url))
    host.client.loads = [PageLoad(url=url, error_code="", status=200)]
    await attached_browser(replace(_OWNER, memories_off=off))
    assert host.blind == [off]


# --- several browsers in one chat --------------------------------------------------------


_WORKER = "subagent_1"


async def _open_named(name: str, *, stream_id: str = _WORKER, worker: bool = True) -> LiveBrowser:
    owner = replace(_OWNER, browser=name, stream_id=stream_id, worker=worker)
    browser, _ = await open_browser(owner, "https://shop.test/", _TASK, {}, _free)
    return browser


async def _working(stream_id: str = _WORKER) -> RunningSubagent:
    subagent = RunningSubagent(
        subagent_id=stream_id,
        subagent_thread_id=f"spawn_{stream_id}",
        integration_id="spawn",
        agent_name="spawn",
        task_summary="Fill a form",
        started_at="2026-12-31T18:00:00+00:00",
        stream_id=stream_id,
        dispatched_by="stream",
    )
    assert await RunningSubagents("c1").claim(subagent)
    return subagent


async def test_each_name_is_its_own_browser_and_the_same_name_the_same_one(host: _Host) -> None:
    main = await _open()
    tally = await _open_named("Tally form")
    again = await _open_named("  tally   FORM ")

    assert again is tally
    assert tally.host.session_id != main.host.session_id
    assert [record.name for record in (await chat_records("c1")).values()] == [None, "Tally form"]


async def test_a_browser_a_subagent_works_in_is_left_alone_by_every_other_run(host: _Host) -> None:
    await _working()
    await _open_named("Tally")
    executor = replace(_OWNER, browser="Tally", stream_id="stream")

    with pytest.raises(BrowserUnavailableError, match='working in browser "Tally"'):
        await attached_browser(executor)


async def test_the_run_a_subagent_reports_to_carries_on_in_its_browser(host: _Host) -> None:
    subagent = await _working()
    opened = await _open_named("Tally")
    async with opened.in_use():
        pass
    await RunningSubagents("c1").deregister(subagent)
    await live.after_subagent("c1", _WORKER, stopped=False)

    kept = present(await load_record(opened.owner.key))
    assert kept.awaiting_user
    executor = replace(_OWNER, browser="Tally", stream_id="stream")
    assert present(await attached_browser(executor)).host.session_id == opened.host.session_id
    assert host.released == []


async def test_a_stopped_subagents_browser_closes_and_its_siblings_stays(host: _Host) -> None:
    for stream_id, name in ((_WORKER, "Tally"), ("subagent_2", "Luma")):
        await _working(stream_id)
        async with (await _open_named(name, stream_id=stream_id)).in_use():
            pass

    await live.after_subagent("c1", _WORKER, stopped=True)

    assert [record.name for record in (await chat_records("c1")).values()] == ["Luma"]
    assert host.ends == [BrowserEnd.STOPPED]


async def test_room_is_made_by_pausing_a_finished_form_never_by_one_being_filled(
    host: _Host,
) -> None:
    """The user's fifth form must not cost them the first."""
    await _open_named("Done", stream_id="subagent_done")
    await _working()
    await _open_named("Filling")

    await _open_named("Next", stream_id="subagent_3")

    assert {record.name for record in (await chat_records("c1")).values()} == {"Filling", "Next"}
    assert [paused.name for paused in (await chat_paused("c1")).values()] == ["Done"]
    # The user was asked nothing yet: no message in the chat, a card in the work still running.
    assert [shown.sink for shown in host.shown] == [f"work:c1:{_WORKER}"]


async def test_a_finished_subagents_form_gives_room_while_the_run_that_waited_for_it_goes_on(
    host: _Host, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    """Found on the real model: subagents the executor waits for share its stream, so the queue never moved."""
    await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}c1", "stream:task")
    await _working("filling")

    async def opened(name: str, thread: str) -> LiveBrowser:
        owner = replace(
            _OWNER, browser=name, stream_id="stream", worker=True, thread_id=f"spawn_{thread}"
        )
        browser, _ = await open_browser(owner, "https://shop.test/", _TASK, {}, _free)
        return browser

    await opened("Filled", "gone")
    await opened("Filling", "filling")
    await opened("Next", "next")

    assert [paused.name for paused in (await chat_paused("c1")).values()] == ["Filled"]
    # Nor may the run that waits, or a sibling, drive the one still being filled.
    with pytest.raises(BrowserUnavailableError, match='working in browser "Filling"'):
        await attached_browser(replace(_OWNER, browser="Filling", stream_id="stream"))


async def test_a_pause_for_room_is_told_in_the_executors_own_work_while_it_runs(
    host: _Host, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    await _open_named("One", stream_id="gone-1")
    await _open_named("Two", stream_id="gone-2")
    await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}c1", "stream:task-9")

    await _open_named("Three", stream_id="gone-3")

    assert [shown.sink for shown in host.shown] == ["work:c1:task-9"]


async def test_a_pause_for_room_is_told_in_the_chat_when_no_work_of_it_runs(host: _Host) -> None:
    await _open_named("One", stream_id="gone-1")
    await _open_named("Two", stream_id="gone-2")

    await _open_named("Three", stream_id="gone-3")

    assert [shown.sink for shown in host.shown] == [f"notice:c1:{_USER}"]


async def test_a_named_browser_left_idle_is_paused_not_closed(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open_named("Tally")
    renewer.key, renewer.expire_after = browser.owner.key, 1

    await live._hold(browser)

    assert [paused.name for paused in (await chat_paused("c1")).values()] == ["Tally"]
    assert host.ends == [BrowserEnd.PAUSED]


async def test_a_subagents_handoff_is_not_answered_until_the_user_says_something(
    host: _Host,
) -> None:
    """The run it reports to starts before the user has said a word: reaching the browser settled the sign-in."""
    worker = await _open_named("YC")
    worker.record.handoff = PendingHandoff(
        handoff_id="h1",
        category=SensitiveCategory.CREDENTIALS,
        mode=HandoffMode.TAKE_OVER,
        url="https://yc.test/login",
        asked_by=_WORKER,
        said=worker.owner.said_so_far,
    )
    await worker.touch()
    told = replace(_OWNER, browser="YC", stream_id="stream")

    before = present(await attached_browser(told))
    assert before.record.handoff is not None

    answered = replace(told, stream_id="stream-2", said_by_user=(*told.said_by_user, "done"))
    after = present(await attached_browser(answered))
    assert after.record.handoff is None


async def test_a_subagents_refused_step_is_not_taken_as_done_until_the_user_says_something(
    host: _Host,
) -> None:
    worker = await _open_named("YC")
    worker.met_user_step(UserOnlyStep.HUMAN_CHECK, "https://yc.test/check")
    await worker.touch()
    told = replace(_OWNER, browser="YC", stream_id="stream")

    before = present(await attached_browser(told))
    assert present(before.record.user_step).waiting

    answered = replace(told, stream_id="stream-2", said_by_user=(*told.said_by_user, "done"))
    after = present(await attached_browser(answered))
    assert not present(after.record.user_step).waiting


async def test_the_executors_own_step_is_answered_by_any_later_run(host: _Host) -> None:
    browser = await _open()
    browser.met_user_step(UserOnlyStep.HUMAN_CHECK, "https://yc.test/check")
    await browser.touch()

    later = present(await attached_browser(replace(_OWNER, stream_id="stream-2")))

    assert not present(later.record.user_step).waiting


async def test_the_named_browser_the_executor_drives_is_never_paused_to_make_room(
    host: _Host, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    await _open_named("Driven", stream_id="stream", worker=False)
    await _open_named("Left", stream_id="earlier", worker=False)
    await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}c1", "stream:task")

    await _open_named("Next", stream_id="stream", worker=False)

    assert [paused.name for paused in (await chat_paused("c1")).values()] == ["Left"]


async def test_a_run_settles_the_named_browsers_it_drove_and_no_other(
    host: _Host, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}c1", "stream:task")
    async with (await _open_named("Mine", stream_id="stream", worker=False)).in_use():
        pass
    await _open_named("Another's")

    await live.after_run("c1", _USER, "task", WorkOutcome.FAILED, waits_on_user=False)

    assert [record.name for record in (await chat_records("c1")).values()] == ["Another's"]


async def test_a_subagents_browser_says_how_it_ended_in_that_subagents_own_work(
    host: _Host,
) -> None:
    for name, stopped in (("Kept", False), ("Stopped", True)):
        await _working(name)
        async with (await _open_named(name, stream_id=name)).in_use():
            pass
        await live.after_subagent("c1", name, stopped=stopped)

    waiting = [(where, card.status, card.browser) for where, card in host.sessions]
    assert waiting == [("work:c1:Kept", BrowserSessionStatus.AWAITING_USER, "Kept")]
    assert [(shown.sink, shown.card.status) for shown in host.shown] == [
        ("work:c1:Stopped", BrowserSessionStatus.CANCELLED)
    ]


async def test_a_named_open_that_cannot_be_recorded_gives_its_context_back(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fails(key: str, saved: BrowserRecord) -> int:
        raise RedisTimeoutError("down")

    monkeypatch.setattr(live, "save_record", fails)

    with pytest.raises(RedisTimeoutError):
        await _open_named("Tally")

    assert [released[:2] for released in host.released] == [("s1", _USER)]
    assert host.shown == []


async def test_the_oldest_browser_is_never_paused_while_a_subagent_fills_it(host: _Host) -> None:
    await _working()
    await _open_named("Filling")
    await _open_named("Done", stream_id="subagent_done")

    await _open_named("Next", stream_id="subagent_3")

    assert [paused.name for paused in (await chat_paused("c1")).values()] == ["Done"]


async def test_the_run_that_met_a_step_only_the_user_can_take_does_not_answer_it(
    host: _Host,
) -> None:
    browser = await _open_named("YC", stream_id="stream", worker=False)
    browser.met_user_step(UserOnlyStep.HUMAN_CHECK, "https://yc.test/check")
    await browser.touch()

    again = present(await attached_browser(browser.owner))

    assert present(again.record.user_step).waiting


async def test_an_open_whose_context_cannot_be_held_leaves_no_record_behind(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def lost(address: object, seconds: float) -> None:
        raise BrowserUnavailableError("The browser host did not answer.")

    monkeypatch.setattr(host.client, "renew_session_lease", lost)

    with pytest.raises(BrowserUnavailableError):
        await _open_named("Tally")

    assert await chat_records("c1") == {}


async def test_a_run_that_asks_about_several_browsers_keeps_every_one_of_them(
    host: _Host, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}c1", "stream:task")
    for name in ("Tally", "Luma"):
        async with (await _open_named(name, stream_id="stream", worker=False)).in_use():
            pass

    await live.after_run("c1", _USER, "task", WorkOutcome.DONE, waits_on_user=True)

    kept = await chat_records("c1")
    assert {record.name: record.awaiting_user for record in kept.values()} == {
        "Tally": True,
        "Luma": True,
    }
