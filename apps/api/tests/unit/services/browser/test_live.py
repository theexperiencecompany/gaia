import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator, Coroutine, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
import time
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import fakeredis.aioredis
import pytest
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.constants.browser import (
    BROWSER_AGENT_NAME,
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
    BROWSER_RELEASE_GRACE_SECONDS,
    BROWSER_RESUMED,
    OPENING_BUSY,
    TOO_MANY_BROWSERS,
    BrowserEnd,
    BrowserEngine,
    BrowserSessionStatus,
    EngineFailure,
    HandoffDecision,
)
from app.constants.cache import EXECUTOR_BUSY_PREFIX
from app.constants.chat import ConversationSource
from app.db.repositories.browser_tasks import browser_task_repository
from app.models.browser_task_models import BrowserTaskDocument
from app.models.conversation_log_models import WorkOutcome
from app.schemas.browser import (
    BrowserResultSnapshot,
    BrowserSecret,
    BrowserSessionSnapshot,
    BrowserTaskFrame,
)
from app.services.browser import ending, live, sinks, tasks
from app.services.browser.driver.page import (
    PASSWORD_SET,
    ActionOutcome,
    FieldValue,
    PageDriver,
    PageElement,
    PageRead,
)
from app.services.browser.ending import Ending
from app.services.browser.exceptions import (
    BrowserConcurrencyLimit,
    BrowserRecordStale,
    BrowserUnavailableError,
    BrowserWaitsOnUser,
)
from app.services.browser.live import (
    LiveBrowser,
    after_run,
    attached_browser,
    end_browser,
    open_browser,
    peeked_browser,
    settle_handoff,
    update_record,
)
from app.services.browser.metering import ModelCall
from app.services.browser.paused import PausedBrowser, save_paused, take_paused
from app.services.browser.session import BrowserHostSession, chrome_host_url
from app.services.browser.sinks import CardSink
from app.services.browser.store import (
    BrowserRecord,
    PendingHandoff,
    UserStep,
    load_record,
    save_record,
    take_record,
    user_records,
)
from app.services.browser.tasks import site_waiting_on_user
from app.services.hil.stamps import stamped
from shared.py.analytics.catalog.base import ServerEvent
from shared.py.analytics.catalog.browser import BrowserTaskFinished
from shared.py.conversation_wire import ToolDataEntry
from tests.unit.services.browser.conftest import (
    PAGE,
    FakeDriver,
    FakeHostClient,
    browser_owner,
    button,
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
    """The browser host, the Browser-Use connection and the release's seams, as the live browser reaches them."""

    opened: list[dict[str, object]] = field(default_factory=list)
    released: list[tuple[str, str, set[str]]] = field(default_factory=list)
    connected: list[dict[str, object]] = field(default_factory=list)
    drivers: list[FakeDriver] = field(default_factory=list)
    failure: EngineFailure | None = None
    probed: list[str] = field(default_factory=list)
    connect_error: Exception | None = None
    leases: list[tuple[str, Coroutine[object, object, None]]] = field(default_factory=list)
    metered: list[tuple[ModelCall, dict[str, object]]] = field(default_factory=list)
    shown: list[_Shown] = field(default_factory=list)
    #: Session cards shown through a sink, with the sink: what the card says the browser is doing.
    sessions: list[tuple[str, BrowserSessionSnapshot]] = field(default_factory=list)
    history: list[tuple[str, BrowserRecord, BrowserResultSnapshot]] = field(default_factory=list)
    #: Why each recorded browser was released, in history's order.
    ends: list[BrowserEnd] = field(default_factory=list)
    events: list[ServerEvent] = field(default_factory=list)
    revoked: list[str] = field(default_factory=list)
    #: The numbered elements every connected page shows.
    page_elements: dict[int, PageElement] = field(default_factory=dict)

    async def open_host_session(
        self, *, user_id: str, host_url: str, start_url: str
    ) -> BrowserHostSession:
        self.opened.append({"user_id": user_id, "host_url": host_url, "start_url": start_url})
        host = host_session(f"s{len(self.opened)}")
        host.login_domains = {"shop.test", "a.test"}
        return host

    async def release_host_session(self, session: BrowserHostSession, user_id: str) -> None:
        self.released.append((session.session_id, user_id, set(session.login_domains)))

    async def connect(
        self, *, cdp_url: str, user_id: str, fortress: bool, engine: BrowserEngine
    ) -> PageDriver:
        self.connected.append(
            {"cdp_url": cdp_url, "user_id": user_id, "fortress": fortress, "engine": engine}
        )
        if self.connect_error is not None:
            raise self.connect_error
        driver = FakeDriver(self.page_elements)
        self.drivers.append(driver)
        return cast(PageDriver, driver)

    async def engine_failure(self, session: BrowserHostSession) -> EngineFailure | None:
        self.probed.append(session.session_id)
        return self.failure

    def spawn(self, coro: Coroutine[object, object, None], *, name: str) -> None:
        self.leases.append((name, coro))

    def meter(self, call: ModelCall, **context: object) -> None:
        self.metered.append((call, context))

    def sink(self, name: str) -> CardSink:
        async def show(entry: ToolDataEntry, words: str) -> None:
            if entry["data"]["kind"] == "session":
                session = BrowserSessionSnapshot.model_validate(entry["data"])
                self.sessions.append((name, session))
                return
            card = BrowserResultSnapshot.model_validate(entry["data"])
            self.shown.append(_Shown(sink=name, card=card, words=words))

        return show

    async def replay(self, session_id: str, shots: list[str]) -> str:
        return f"https://replay.test/{session_id}/{len(shots)}"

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
    async def hold(self) -> AsyncIterator[bool]:
        async with self._lock:
            yield True


@pytest.fixture
def host(
    monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis
) -> Iterator[_Host]:
    fake = _Host()
    locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
    monkeypatch.setattr(live, "DistributedLock", lambda key, **_: _ProcessLock(locks[key]))
    monkeypatch.setattr(live, "_LIVE", {})
    monkeypatch.setattr(live, "open_host_session", fake.open_host_session)
    monkeypatch.setattr(live, "release_host_session", fake.release_host_session)
    monkeypatch.setattr(live, "engine_failure", fake.engine_failure)
    monkeypatch.setattr(live, "spawn_background_task", fake.spawn)
    monkeypatch.setattr(live, "meter_call", fake.meter)
    monkeypatch.setattr(live, "notice_sink", lambda cid, uid: fake.sink(f"notice:{cid}:{uid}"))
    monkeypatch.setattr(sinks, "notice_sink", lambda cid, uid: fake.sink(f"notice:{cid}:{uid}"))
    monkeypatch.setattr(sinks, "work_sink", lambda cid, task: fake.sink(f"work:{cid}:{task}"))
    monkeypatch.setattr(live, "work_sink", lambda cid, task: fake.sink(f"work:{cid}:{task}"))
    monkeypatch.setattr(ending, "release_host_session", fake.release_host_session)
    monkeypatch.setattr(ending, "create_replay_link", fake.replay)
    monkeypatch.setattr(ending, "record_browser_task", fake.record_task)
    monkeypatch.setattr(ending, "capture", fake.capture)
    monkeypatch.setattr(ending, "revoke_handoff_live_code", fake.revoke)
    monkeypatch.setattr(PageDriver, "connect", fake.connect)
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
    assert host.connected == [
        {
            "cdp_url": "ws://host/cdp/s1",
            "user_id": _USER,
            "fortress": False,
            "engine": BrowserEngine.CHROMIUM,
        }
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


async def test_an_open_that_cannot_connect_releases_the_context_and_its_record(
    host: _Host,
) -> None:
    host.connect_error = BrowserUnavailableError("no CDP")
    with pytest.raises(BrowserUnavailableError, match="no CDP"):
        await _open()
    assert [released[:2] for released in host.released] == [("s1", _USER)]
    assert await load_record("c1") is None
    assert live._LIVE == {}


async def test_another_users_record_is_refused_and_left_alone(host: _Host) -> None:
    await save_record("c1", record(user_id="65a1b2c3d4e5f6a7b8c9d0ff"))
    with pytest.raises(BrowserUnavailableError) as refused:
        await attached_browser(_OWNER)
    assert str(refused.value) == _FOREIGN_BROWSER
    assert host.connected == []
    assert await load_record("c1") is not None


async def test_a_record_whose_context_is_gone_from_its_host_is_released_with_a_card(
    host: _Host,
) -> None:
    await save_record("c1", record("s7", _USER))
    host.failure = EngineFailure.SESSION_GONE
    assert await attached_browser(_OWNER) is None
    assert host.probed == ["s7"]
    assert await load_record("c1") is None
    assert host.connected == []
    [shown] = host.shown
    assert (shown.sink, shown.card.status) == (f"notice:c1:{_USER}", BrowserSessionStatus.FAILED)


async def test_a_record_another_process_opened_is_reattached(host: _Host) -> None:
    saved = record("s7", _USER).model_copy(update={"steps": 4})
    await save_record("c1", saved)
    browser = await attached_browser(_OWNER)
    assert browser is not None
    assert host.connected[0]["cdp_url"] == "ws://host/cdp/s7"
    assert browser.record == saved
    assert browser.secrets.names == []
    assert not browser.snapshotted
    assert len(host.leases) == 1


async def test_a_newer_record_from_another_process_wins_over_this_processs_copy(
    host: _Host,
) -> None:
    """S6: a process kept its stale copy, so its element numbers and step count outlived the newer record."""
    browser = await _open()
    browser.snapshotted = True
    elsewhere = record("s1", _USER).model_copy(update={"generation": browser.record.generation})
    elsewhere.steps = 9
    await save_record("c1", elsewhere)
    reattached = await attached_browser(_OWNER)
    assert reattached is not None
    assert reattached is not browser
    assert not reattached.snapshotted
    assert reattached.record.steps == 9
    assert host.drivers[0].disconnected
    assert not host.drivers[1].disconnected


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
    assert host.drivers[0].disconnected


async def test_touch_saves_the_secret_names_never_their_values_and_ends_a_wait(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    browser = live_browser()
    browser.secrets.add({"pw": _SECRET})
    browser.record.awaiting_user = True
    await browser.touch()
    raw = await fake_redis.get("browser:live:c1")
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
        browser.record.guesses["City"] = "Pune"
    saved = await load_record("c1")
    assert saved is not None and saved.guesses == {"City": "Pune"}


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


def test_a_model_call_is_metered_to_the_owner_their_conversation_and_run_as_it_lands(
    host: _Host,
) -> None:
    owner = browser_owner(user_id=_USER, conversation_id="c1", root_request_id="req-1")
    browser = live_browser(owner=owner)
    call = ModelCall(model="m", input_tokens=10, output_tokens=2)
    browser.meter(call)
    assert host.metered == [
        (
            call,
            {
                "user_id": _USER,
                "conversation_id": "c1",
                "root_request_id": "req-1",
                "agent_name": BROWSER_AGENT_NAME,
            },
        )
    ]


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


# --- secrets across processes -------------------------------------------------------


def test_a_placeholder_this_process_holds_is_usable() -> None:
    browser = live_browser()
    browser.secrets.add({"pw": _SECRET})
    assert browser.unusable_secrets("type <secret>pw</secret>") is None


def test_a_secret_given_in_another_process_is_refused_with_a_request_to_pass_it_again() -> None:
    """S7: a browser reattached in another process typed nothing for a placeholder and said it was not for the site."""
    browser = live_browser()
    browser.record.secret_names = ["pw"]
    refused = browser.unusable_secrets('{"text": "<secret>pw</secret>"}')
    assert refused is not None
    assert "<secret>pw</secret>" not in refused and "pw" in refused
    assert "Pass the secrets again" in refused


def test_a_secret_never_given_is_named_as_unknown() -> None:
    refused = live_browser().unusable_secrets("<secret>card</secret>")
    assert refused is not None and "names no secret" in refused


# --- the one release path -----------------------------------------------------------


async def test_close_releases_once_with_a_completed_card_history_and_one_event(
    host: _Host,
) -> None:
    browser = await _open()
    closed: list[bool] = []
    browser.scope.callback(lambda: closed.append(True))
    browser.record.frames.append(BrowserTaskFrame(url="1.jpg", caption="Opened"))
    ended = await end_browser("c1", Ending(BrowserEnd.CLOSED, "Bought it"), host.sink("stream"))
    assert ended
    assert not await end_browser("c1", Ending.of(BrowserEnd.STOPPED), host.sink("stream"))
    assert await load_record("c1") is None
    assert [released[:2] for released in host.released] == [("s1", _USER)]
    assert host.drivers[0].disconnected
    assert closed == [True]
    assert live._LIVE == {}
    [shown] = host.shown
    assert shown.sink == "stream"
    assert shown.card == BrowserResultSnapshot(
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

    def bump(saved: BrowserRecord) -> int:
        saved.actions += 1
        return saved.actions

    monkeypatch.setattr(live, "save_record", racing_save)
    assert await update_record("c1", bump) == 1
    stored = await load_record("c1")
    assert stored is not None and (stored.steps, stored.actions) == (7, 1)


# --- the holder's checks -------------------------------------------------------------


class _Renewals:
    """The holding process's deadline checks; the record's deadline passes once expire_after checks ran."""

    def __init__(self, redis: fakeredis.aioredis.FakeRedis) -> None:
        self.redis = redis
        self.expire_after: int | None = None
        self.beats = 0

    async def expire_when_due(self) -> None:
        self.beats += 1
        if self.beats == self.expire_after:
            stored = await load_record("c1")
            assert stored is not None
            stored.deadline = time.time() - 1
            await self.redis.set(_KEY, stored.model_dump_json(), keepttl=True)


_KEY = "browser:live:c1"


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
    assert host.drivers[0].disconnected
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
    assert host.drivers[0].disconnected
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


def _waiting(saved: BrowserRecord) -> None:
    saved.awaiting_user = True
    saved.user_step = UserStep(url="https://accounts.shop.test/login")
    saved.guesses["City"] = "Pune"
    saved.secret_names = ["pw"]


async def test_a_browser_waiting_on_the_user_past_its_window_is_paused_with_what_reopens_it(
    host: _Host, renewer: _Renewals
) -> None:
    """A browser waiting on the user held its Chrome context for hours, then closed losing the form."""
    browser = await _open({"pw": _SECRET})
    await update_record("c1", _waiting)
    host.drivers[0].page = replace(
        PAGE,
        url="https://shop.test/apply",
        field_values=(
            FieldValue(label="Full name", value="Ada"),
            FieldValue(label="Password", value="(set)"),
        ),
    )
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
            FieldValue(label="Password", value="(set)"),
        ],
        guesses={"City": "Pune"},
        secret_names=["pw"],
        user_step=UserStep(url="https://accounts.shop.test/login"),
    )


async def test_an_idle_browser_past_its_window_is_closed_and_not_kept(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open()
    renewer.expire_after = 1
    await live._hold(browser)
    assert host.shown[0].words == BROWSER_END_SUMMARY[BrowserEnd.IDLE]
    assert await take_paused("c1") is None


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
                FieldValue(label="Password", value="(set)"),
            ],
            guesses={"City": "Pune"},
            secret_names=["pw"],
            user_step=UserStep(url="https://accounts.shop.test/login"),
        ),
    )
    browser = await attached_browser(_OWNER)
    assert browser is not None
    # Reopened, it still names the step it waited on, so its release frees that site.
    assert browser.record.user_step == UserStep(url="https://accounts.shop.test/login")
    assert host.opened[0]["start_url"] == "https://shop.test/apply"
    driver = host.drivers[0]
    assert driver.acted[0][:2] == ("navigate", {"url": "https://shop.test/apply", "new_tab": False})
    assert driver.restored == [FieldValue(label="Full name", value="Ada")]
    assert (browser.record.guesses, browser.record.secret_names) == ({"City": "Pune"}, ["pw"])
    assert not browser.snapshotted
    told = browser.said("snapshot")
    assert "reopened on https://shop.test/apply" in told and "Full name = Ada" in told
    assert "password again" in told and told.endswith("\nsnapshot")
    assert browser.said("snapshot") == "snapshot"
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


# --- the approval gate's read -------------------------------------------------------

_SUBMIT = "browser_submit"
_PAY_ARGS: dict[str, object] = {"index": 1, "label": "Pay $20", "site": "shop.test", "why": "Pays."}


async def _gate_reads() -> dict[str, object]:
    return await stamped(_SUBMIT, dict(_PAY_ARGS), _USER, "c1")


async def test_the_gate_never_reopens_a_paused_browser(host: _Host) -> None:
    paused = PausedBrowser(user_id=_USER, task=_TASK, source=None, url="https://shop.test/pay")
    await save_paused("c1", paused)

    assert (await _gate_reads())["kind"] is None

    assert host.opened == []
    assert await take_paused("c1") == paused


async def test_the_gate_leaves_the_runs_owner_tally_and_record_alone(host: _Host) -> None:
    host.page_elements[1] = button("Pay $20")
    runs = replace(_OWNER, stream_id="run-1")
    browser, _ = await open_browser(runs, "https://shop.test/", _TASK, {}, _free)
    browser.snapshotted = True
    browser.this_run().visits["https://shop.test/#a"] = 2
    await browser.touch()
    generation = browser.record.generation

    assert (await _gate_reads())["kind"] == "pay"

    assert browser.owner is runs
    assert browser.record.run.visits == {"https://shop.test/#a": 2}
    stored = await load_record("c1")
    assert stored is not None and stored.generation == generation


async def test_the_gate_reads_another_processs_browser_and_keeps_nothing_of_it(
    host: _Host,
) -> None:
    host.page_elements[1] = button("Pay $20")
    await save_record("c1", record("s7", _USER))

    assert (await _gate_reads())["kind"] == "pay"

    assert live._LIVE == {}
    assert host.leases == []
    assert host.drivers[0].disconnected


async def test_an_approval_binds_the_browser_and_the_form_it_was_asked_on(host: _Host) -> None:
    host.page_elements[1] = button("Pay $20")
    browser = await _open()
    browser.snapshotted = True
    asked = await _gate_reads()
    assert asked["session"] == "s1"

    host.drivers[0].form_state = "card-changed"
    assert (await _gate_reads())["form"] != asked["form"]

    await end_browser("c1", Ending.of(BrowserEnd.STOPPED), host.sink("stopped"))
    reopened = await _open()
    reopened.snapshotted = True
    assert (await _gate_reads())["session"] == "s2"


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
    host.drivers[0].page = replace(
        PAGE,
        field_values=(
            FieldValue(label="API key", value="sk-live-9f3a"),
            FieldValue(label="Full name", value="Ada"),
        ),
    )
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
    host.drivers[-1].page = replace(
        PAGE,
        field_values=(
            FieldValue(label="API key", value="sk-live-9f3a"),
            FieldValue(label="Note", value=""),
        ),
    )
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
    told = browser.said("snapshot")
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
    browser = await _open()
    stored = await load_record("c1")
    assert stored is not None
    await end_browser("c1", Ending.of(BrowserEnd.STOPPED), host.sink("elsewhere"))
    await live._pause("c1", stored, browser.driver, browser.secrets)
    assert await take_paused("c1") is None


async def test_a_reopen_that_fails_keeps_the_pause_and_ends_the_new_browser(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B9: a failed reopen lost the pause and left a blank context holding a cap slot."""
    paused = PausedBrowser(user_id=_USER, task=_TASK, source=None, url="https://shop.test/apply")
    await save_paused("c1", paused)
    connect = host.connect

    async def unreachable(
        *, cdp_url: str, user_id: str, fortress: bool, engine: BrowserEngine
    ) -> PageDriver:
        driver = await connect(cdp_url=cdp_url, user_id=user_id, fortress=fortress, engine=engine)
        cast(FakeDriver, driver).outcomes["navigate"] = ActionOutcome(
            error="net::ERR_NAME_NOT_RESOLVED", content=None
        )
        return driver

    monkeypatch.setattr(PageDriver, "connect", unreachable)
    with pytest.raises(BrowserUnavailableError, match="Could not reopen"):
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
    assert paused is not None and paused.url == PAGE.url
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
        await asyncio.sleep(0.05)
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


def _pages(host: _Host, monkeypatch: pytest.MonkeyPatch, page: PageRead) -> None:
    """Make every browser this test connects read page."""
    connect = host.connect

    async def connecting(
        *, cdp_url: str, user_id: str, fortress: bool, engine: BrowserEngine
    ) -> PageDriver:
        driver = await connect(cdp_url=cdp_url, user_id=user_id, fortress=fortress, engine=engine)
        cast(FakeDriver, driver).page = page
        return driver

    monkeypatch.setattr(PageDriver, "connect", connecting)


async def test_the_lease_a_new_browser_spawns_holds_that_browser(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _open()
    renewer.expire_after = 1
    [(_, lease)] = host.leases
    await lease
    assert renewer.beats == 2
    assert await load_record("c1") is None
    assert browser.driver is host.drivers[0] and host.drivers[0].disconnected


async def test_a_peek_names_the_live_session_and_whether_its_page_was_numbered(
    host: _Host,
) -> None:
    browser = await _open()
    browser.snapshotted = True
    async with peeked_browser(_USER, "c1") as peek:
        assert peek is not None
        assert (peek.session_id, peek.snapshotted) == ("s1", True)
        assert peek.driver is browser.driver


async def test_a_peek_at_another_processs_browser_connects_as_its_record_says(
    host: _Host,
) -> None:
    await save_record("c1", record("s7", _USER))
    async with peeked_browser(_USER, "c1") as peek:
        assert peek is not None
        assert (peek.session_id, peek.snapshotted) == ("s7", False)
    assert host.connected == [
        {
            "cdp_url": "ws://host/cdp/s7",
            "user_id": _USER,
            "fortress": False,
            "engine": BrowserEngine.CHROMIUM,
        }
    ]


async def test_a_peek_never_reads_through_a_copy_of_an_older_context(host: _Host) -> None:
    old = await _open()
    replaced = record("s9", _USER).model_copy(update={"generation": old.record.generation})
    await save_record("c1", replaced)
    async with peeked_browser(_USER, "c1") as peek:
        assert peek is not None
        assert peek.session_id == "s9"
        assert peek.driver is not old.driver
    assert not host.drivers[0].disconnected
    assert host.drivers[1].disconnected


async def test_a_peek_at_another_users_browser_is_refused(host: _Host) -> None:
    await save_record("c1", record(user_id="65a1b2c3d4e5f6a7b8c9d0ff"))
    with pytest.raises(BrowserUnavailableError) as refused:
        async with peeked_browser(_USER, "c1"):
            pass
    assert str(refused.value) == _FOREIGN_BROWSER
    assert host.connected == []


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
        async def hold(self) -> AsyncIterator[bool]:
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
    host.drivers[0].page = replace(
        PAGE,
        field_values=(
            FieldValue(label="API key", value="sk-live-9f3a"),
            FieldValue(label="Full name", value="Ada"),
        ),
    )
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
    _pages(
        host,
        monkeypatch,
        replace(PAGE, field_values=(FieldValue(label="API key", value="sk-live-9f3a"),)),
    )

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
    browser = await attached_browser(_OWNER)
    assert browser is not None
    assert browser.said("snapshot") == (
        BROWSER_RESUMED.format(url="https://shop.test/apply", filled="Full name = Ada; City = Pune")
        + "\nsnapshot"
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
        await asyncio.sleep(0.01)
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
    browser = await _open()
    stored = await load_record("c1")
    assert stored is not None

    async def unreadable() -> PageRead:
        raise RuntimeError("tab crashed")

    monkeypatch.setattr(browser.driver, "read", unreadable)
    with pytest.raises(RuntimeError, match="tab crashed"):
        await live._pause("c1", stored, browser.driver, browser.secrets)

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
