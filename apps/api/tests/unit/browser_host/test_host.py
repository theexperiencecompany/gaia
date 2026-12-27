"""The browser host's session registry, leases, admission and engine supervision.

Sessions run against FakeEngine (contexts, pages, cookies and storage are real
state) and engines are StubEngines, so these assert what the host ends up
holding and doing, never which frames it sent in which order.
"""

from __future__ import annotations

import asyncio
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

from playwright.sync_api import StorageState
import pytest

from app.browser_host import host as host_mod
from app.browser_host.cdp_mux import CdpCommandError, CDPTimeoutError
from app.browser_host.engine import ChromiumBinary
from app.browser_host.host import (
    AtCapacityError,
    BrowserHost,
    EngineUnresponsiveError,
    HostSession,
    SessionNotFoundError,
)
from app.browser_host.wire import BrowserHolder, HealthResponse, SessionInfo
from app.config.browser_host_settings import browser_host_settings
from app.constants.browser import (
    BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS,
    BROWSER_SESSION_LEASE_SECONDS,
    BrowserEngine,
    EngineExit,
    HostAdmissionRefusal,
    HostSessionEnd,
)
from shared.py.wide_events import log, spawn_logged_task
from tests.helpers import last_await
from tests.unit.browser_host.conftest import (
    FAKE_ROOT_WS_URL,
    AdmissionProbe,
    FakeEngine,
    FakeMux,
    Launcher,
    StubEngine,
    as_engine,
    make_host,
)

_ORIGIN = "https://app.example.com"
_LOGIN: StorageState = {
    "cookies": [
        {
            "name": "sid",
            "value": "secret",
            "domain": ".example.com",
            "path": "/",
            "expires": 1_900_000_000,
            "httpOnly": True,
            "secure": True,
            "sameSite": "Lax",
        }
    ],
    "origins": [{"origin": _ORIGIN, "localStorage": [{"name": "token", "value": "t-1"}]}],
}


@pytest.fixture
def engine() -> FakeEngine:
    return FakeEngine()


# --- a session: its context, its seeded login, its dump ---


@pytest.mark.unit
async def test_a_new_session_is_its_own_context_with_one_page_the_host_holds(
    engine: FakeEngine,
) -> None:
    host = make_host(mux=engine)

    session = await host.create_context(None)

    context = engine.contexts[session.context_id]
    assert context["download"] == "deny"
    assert [t for t, p in engine.pages.items() if p["context"] == session.context_id] == [
        session.target_id
    ]
    assert engine.sessions[session.page_session] == session.target_id
    assert ("Page.enable", None, session.page_session) in engine.calls
    assert host.get(session.session_id) is session
    assert session.cdp_token
    assert session.live_token
    assert session.cdp_token != session.live_token
    assert host._pending_slots == 0


@pytest.mark.unit
async def test_a_saved_login_is_seeded_into_its_context_and_its_page(engine: FakeEngine) -> None:
    host = make_host(mux=engine)

    session = await host.create_context(_LOGIN)

    assert engine.contexts[session.context_id]["cookies"][0]["value"] == "secret"
    assert engine.contexts[""]["cookies"] == []
    scripts = engine.pages[session.target_id]["scripts"]
    assert len(scripts) == 1
    assert _ORIGIN in scripts[0]
    assert "t-1" in scripts[0]


@pytest.mark.unit
async def test_every_page_of_a_session_is_drawn_at_one_pixel_per_css_pixel(
    engine: FakeEngine,
) -> None:
    """The engine paints for the sharpest viewer: left at that, each page GAIA works on costs four times the memory."""
    host = make_host(mux=engine)
    session = await host.create_context(None)
    popup = engine.open_page(session.context_id, url="https://shop.example/popup")
    stranger = engine.open_page("", url="https://shop.example/")

    for target_id, context_id in ((popup, session.context_id), (stranger, "")):
        info = {"targetId": target_id, "type": "page", "browserContextId": context_id}
        engine.emit({"method": "Target.targetCreated", "params": {"targetInfo": info}})
    await asyncio.sleep(0.01)

    for page in (session.target_id, popup):
        assert engine.pages[page]["metrics"]["deviceScaleFactor"] == 1
    assert "metrics" not in engine.pages[stranger]


@pytest.mark.unit
async def test_a_login_survives_the_round_trip_through_a_session(engine: FakeEngine) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(_LOGIN)
    page = engine.pages[session.target_id]
    page["url"], page["storage"] = f"{_ORIGIN}/home", {"token": "t-2"}
    samples = session.metrics.memory_mb.count

    state = await host.dispose_context(session.session_id)

    assert session.metrics.memory_mb.count == samples + 1
    cookie = state["cookies"][0]
    assert (cookie["name"], cookie["value"], cookie["domain"]) == ("sid", "secret", ".example.com")
    assert cookie.get("sameSite") == "Lax"
    assert state["origins"] == [
        {"origin": _ORIGIN, "localStorage": [{"name": "token", "value": "t-2"}]}
    ]
    assert session.context_id not in engine.contexts
    assert engine.close_count == 1
    assert host.get(session.session_id) is None


@pytest.mark.unit
async def test_the_dump_reports_a_cleared_store_but_no_opaque_origin(engine: FakeEngine) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    engine.pages[session.target_id]["url"] = f"{_ORIGIN}/signed-out"
    engine.open_page(session.context_id, url="about:blank")
    engine.open_page("someone-else", url="https://other.example/", storage={"k": "v"})

    state = await host.dispose_context(session.session_id)

    assert state["origins"] == [{"origin": _ORIGIN, "localStorage": []}]


@pytest.mark.unit
async def test_a_page_that_cannot_be_read_is_left_out_not_the_dump(engine: FakeEngine) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    engine.pages[session.target_id].update(url=f"{_ORIGIN}/", storage={"a": "1"})
    broken = engine.open_page(session.context_id, url="https://broken.example/", storage={"b": "2"})
    engine.unreadable.add(broken)

    state = await host.dispose_context(session.session_id)

    assert state["origins"] == [{"origin": _ORIGIN, "localStorage": [{"name": "a", "value": "1"}]}]
    assert engine.detached and all(s != session.page_session for s in engine.detached)


@pytest.mark.unit
async def test_a_dump_that_fails_still_ends_the_session(engine: FakeEngine) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    engine.hang_on = "Storage.getCookies"
    engine.send_error = None

    async def _dump_then_fail() -> None:
        await engine.hang_started.wait()
        engine.hang_on = None
        engine.send_error = CdpCommandError({"message": "gone"})

    with pytest.raises(asyncio.TimeoutError):
        await asyncio.gather(
            asyncio.wait_for(host.dispose_context(session.session_id), 0.05), _dump_then_fail()
        )

    assert host.get(session.session_id) is None
    assert engine.close_count == 1


@pytest.mark.unit
async def test_a_session_on_a_down_engine_refuses_its_dump(engine: FakeEngine) -> None:
    stub = StubEngine()
    host = make_host(stub, mux=engine)
    session = await host.create_context(None)
    stub.is_alive = False

    with pytest.raises(EngineUnresponsiveError):
        await host.dispose_context(session.session_id)
    assert host.get(session.session_id) is None
    assert "Target.disposeBrowserContext" not in engine.methods


@pytest.mark.unit
async def test_an_unknown_session_is_not_found_everywhere() -> None:
    host = make_host()
    with pytest.raises(SessionNotFoundError):
        await host.dispose_context("ghost")
    with pytest.raises(SessionNotFoundError):
        await host.session_info("ghost")
    with pytest.raises(SessionNotFoundError):
        host.renew_lease("ghost", BROWSER_SESSION_LEASE_SECONDS)


# --- how a session ends: lease, connection, create failure ---


@pytest.mark.unit
async def test_a_session_whose_lease_is_not_renewed_is_disposed(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(host_mod, "BROWSER_SESSION_LEASE_SECONDS", 0.02)
    host = make_host(mux=engine)
    session = await host.create_context(None)

    await asyncio.wait_for(engine.wait_closed(), 1.0)

    assert host.get(session.session_id) is None
    assert session.context_id not in engine.contexts


@pytest.mark.unit
async def test_a_renewed_lease_replaces_the_one_it_renews(engine: FakeEngine) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    first = cast(asyncio.TimerHandle, session.lease)

    host.renew_lease(session.session_id, 1890.0)

    renewed = cast(asyncio.TimerHandle, session.lease)
    assert first.cancelled()
    assert not renewed.cancelled()
    # As long as the record it backs: the lease no longer depends on a process renewing it.
    assert renewed.when() - asyncio.get_running_loop().time() == pytest.approx(1890.0, abs=1.0)


@pytest.mark.unit
async def test_a_disposed_session_holds_no_lease_to_run_out(engine: FakeEngine) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    lease = cast(asyncio.TimerHandle, session.lease)

    await host.dispose_context(session.session_id)

    assert lease.cancelled()
    assert session.lease is None
    assert engine.methods.count("Target.disposeBrowserContext") == 1


@pytest.mark.unit
async def test_a_session_whose_connection_drops_is_gone(
    engine: FakeEngine, spawned: _Spawned
) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)

    await engine.close()
    await spawned.settled(session)

    assert host.get(session.session_id) is None
    assert session.lease is None


@pytest.mark.unit
async def test_a_failed_create_frees_its_slot_and_its_connection(engine: FakeEngine) -> None:
    host = make_host(mux=engine)
    engine.send_error = CdpCommandError({"message": "boom"})

    with pytest.raises(CdpCommandError):
        await host.create_context(None)

    assert host._pending_slots == 0
    assert host._sessions == {}
    assert engine.close_count == 1


@pytest.mark.unit
async def test_a_create_with_no_engine_serving_says_so_and_frees_its_slot() -> None:
    host = BrowserHost(on_fatal=MagicMock())

    with pytest.raises(EngineUnresponsiveError):
        await host.create_context(None)
    assert host._pending_slots == 0


@pytest.mark.unit
async def test_a_create_refused_by_a_dead_engine_leaves_it_counted_idle() -> None:
    stub = StubEngine()
    stub.is_alive = False
    host = make_host(stub)

    with pytest.raises(EngineUnresponsiveError):
        await host.create_context(None)
    assert host._creating[as_engine(stub)] == 0


# --- admission ---


@pytest.mark.unit
async def test_a_create_is_admitted_up_to_the_watermark_exactly(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_MEMORY_HIGH_WATERMARK", 0.5)
    host = make_host(mux=engine, memory=AdmissionProbe(450.0, 1000.0))

    await host.create_context(None)
    with pytest.raises(AtCapacityError) as refused:
        await host.create_context(None)

    assert refused.value.gate is HostAdmissionRefusal.MEMORY
    assert str(refused.value) == "at capacity (memory)"
    assert (refused.value.used_mb, refused.value.limit_mb) == (450.0, 1000.0)
    assert refused.value.sessions == 1
    assert refused.value.pending == 0
    assert refused.value.projected_mb > 500.0


@pytest.mark.unit
async def test_the_session_ceiling_is_a_backstop_that_zero_turns_off(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_MAX_SESSIONS", 1)
    host = make_host(mux=engine)
    await host.create_context(None)
    with pytest.raises(AtCapacityError) as refused:
        await host.create_context(None)
    assert refused.value.gate is HostAdmissionRefusal.SESSION_CEILING

    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_MAX_SESSIONS", 0)
    await host.create_context(None)
    assert len(host._sessions) == 2


@pytest.mark.unit
async def test_a_refused_create_waits_for_a_session_to_end_before_its_429(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_MAX_SESSIONS", 1)
    monkeypatch.setattr(host_mod, "_ADMISSION_WAIT_SECONDS", 5.0)
    probe = AdmissionProbe()
    host = make_host(mux=engine, memory=probe)
    first = await host.create_context(None)

    waiting = asyncio.create_task(host.create_context(None))
    await probe.until_asked(2)
    assert not waiting.done()
    await host.dispose_context(first.session_id)
    second = await asyncio.wait_for(waiting, 1.0)

    assert host.get(second.session_id) is second


@pytest.mark.unit
async def test_every_create_in_flight_reserves_its_cost(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_MEMORY_HIGH_WATERMARK", 1.0)
    host = make_host(mux=engine, memory=AdmissionProbe(0.0, 90.0))
    engine.hang_on = "Target.createBrowserContext"
    first = asyncio.create_task(host.create_context(None))
    await engine.hang_started.wait()

    with pytest.raises(AtCapacityError) as refused:
        await host.create_context(None)

    assert refused.value.pending == 1
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert host._pending_slots == 0


@pytest.mark.unit
async def test_the_next_sessions_cost_is_the_serving_engines_measured_average_floored(
    engine: FakeEngine,
) -> None:
    stub = StubEngine(memory_mb=500.0)
    stub.base_memory_mb = 100.0
    host = make_host(stub, mux=engine)
    assert await host._estimate_session_cost_mb() == host_mod._SESSION_COST_FLOOR_MB

    await host.create_context(None)
    await host.create_context(None)
    assert await host._estimate_session_cost_mb() == 200.0

    stub.current_memory_mb = 110.0
    assert await host._estimate_session_cost_mb() == host_mod._SESSION_COST_FLOOR_MB
    stub.current_memory_mb = None
    assert await host._estimate_session_cost_mb() == host_mod._SESSION_COST_FLOOR_MB
    host._engine = None
    assert await host._estimate_session_cost_mb() == host_mod._SESSION_COST_FLOOR_MB


# --- engines: supervision, failure, recycling ---


@pytest.mark.unit
async def test_start_launches_the_configured_engine_and_watches_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE", BrowserEngine.CHROMIUM)
    chrome = ChromiumBinary(path="/opt/chrome", fortress=False)
    monkeypatch.setattr(host_mod, "resolve_chromium_binary", lambda: chrome)
    stub = StubEngine()
    launcher = Launcher(stub)
    host = make_host(launch=launcher)

    await host.start()

    assert host._chromium == chrome
    assert host.engine_up
    assert as_engine(stub) in host._supervisors
    await host.stop()
    assert stub.shutdowns == [True]
    assert not host.engine_up


@pytest.mark.unit
async def test_an_obscura_host_never_resolves_a_chromium_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE", BrowserEngine.OBSCURA)
    resolve = MagicMock()
    monkeypatch.setattr(host_mod, "resolve_chromium_binary", resolve)
    launcher = Launcher(StubEngine())
    host = make_host(launch=launcher)

    await host.start()

    resolve.assert_not_called()
    await host.stop()


@pytest.mark.unit
async def test_a_failed_engine_takes_its_sessions_with_it_and_is_replaced(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = StubEngine(), StubEngine()
    launcher = Launcher(first, second)
    on_fatal = MagicMock()
    host = make_host(on_fatal=on_fatal, launch=launcher, mux=engine)
    await host.start()
    session = await host.create_context(None)

    supervisor = host._supervisors[as_engine(first)]
    first.fail(EngineExit.STOPPED_ANSWERING)
    await supervisor

    assert host.get(session.session_id) is None
    assert engine.closed
    assert first.shutdowns == [False]
    assert host._engine is as_engine(second)
    on_fatal.assert_not_called()
    await host.stop()


@pytest.mark.unit
async def test_a_host_that_cannot_relaunch_its_engine_gives_up_for_a_restart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = StubEngine()
    launcher = Launcher(first)
    launched = launcher.launched
    on_fatal = MagicMock()
    host = make_host(on_fatal=on_fatal, launch=launcher)
    await host.start()
    assert launched == [first]

    supervisor = host._supervisors[as_engine(first)]
    first.fail()
    await supervisor

    on_fatal.assert_called_once_with()
    assert host.failed
    assert not host.engine_up


@pytest.mark.unit
async def test_a_stopping_host_does_not_relaunch_a_failed_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = StubEngine()
    launcher = Launcher(first, StubEngine())
    host = make_host(launch=launcher)
    await host.start()
    host._stopping.set()

    await host._engine_lost(as_engine(first))

    assert host._engine is as_engine(first)


async def _session_on(host: BrowserHost) -> str:
    return (await host.create_context(None)).session_id


@pytest.mark.unit
async def test_an_engine_over_its_limit_drains_while_a_fresh_one_takes_new_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE_RECYCLE_MB", 1000)
    old, fresh = StubEngine(memory_mb=900.0), StubEngine(memory_mb=100.0)
    launcher = Launcher(old, fresh)
    host = make_host(launch=launcher)
    await host.start()
    leaving = await _session_on(host)
    staying = await _session_on(host)

    old.current_memory_mb = 1200.0
    await host.dispose_context(leaving)

    assert host._engine is as_engine(fresh)
    assert as_engine(old) in host._retiring
    assert old.shutdowns == []
    newcomer = await _session_on(host)
    assert host._sessions[newcomer].engine is as_engine(fresh)

    await host.dispose_context(staying)
    assert old.shutdowns == [True]
    assert host._retiring == set()
    await host.stop()


@pytest.mark.unit
async def test_an_idle_engine_over_its_limit_is_replaced_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE_RECYCLE_MB", 1000)
    old, fresh = StubEngine(memory_mb=1200.0), StubEngine()
    launcher = Launcher(old, fresh)
    host = make_host(launch=launcher)
    await host.start()

    await host.dispose_context(await _session_on(host))

    assert host._engine is as_engine(fresh)
    assert old.shutdowns == [True]
    assert host._retiring == set()
    await host.stop()


@pytest.mark.parametrize(("limit", "rss"), [(1000, 1000.0), (None, 5000.0), (1000, None)])
@pytest.mark.unit
async def test_an_engine_within_its_limit_or_unmeasured_keeps_serving(
    monkeypatch: pytest.MonkeyPatch, limit: int | None, rss: float | None
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE_RECYCLE_MB", limit)
    stub = StubEngine()
    stub.current_memory_mb = rss
    launcher = Launcher(stub, StubEngine())
    launched = launcher.launched
    host = make_host(launch=launcher)
    await host.start()

    await host.dispose_context(await _session_on(host))

    assert launched == [stub]
    await host.stop()


@pytest.mark.unit
async def test_a_replacement_that_fails_to_launch_leaves_the_old_engine_serving(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE_RECYCLE_MB", 1000)
    old = StubEngine(memory_mb=2000.0)
    launcher = Launcher(old)
    host = make_host(launch=launcher)
    await host.start()

    await host.dispose_context(await _session_on(host))

    assert host._engine is as_engine(old)
    assert old.shutdowns == []
    await host.stop()


# --- what the host reports ---


@pytest.mark.unit
async def test_session_info_reads_the_focused_page_and_answers_on_the_root(
    engine: FakeEngine,
) -> None:
    stub = StubEngine()
    host = make_host(stub, mux=engine)
    session = await host.create_context(None)
    second = engine.open_page(session.context_id, url="https://second.example/")
    host.note_focus(session.session_id, second)

    info = await host.session_info(session.session_id)

    assert info.live is True
    assert info.url == "https://second.example/"
    stub.answers = False
    with pytest.raises(EngineUnresponsiveError):
        await host.session_info(session.session_id)


@pytest.mark.unit
async def test_session_info_after_a_sign_in_popup_closed_itself_names_the_page_behind_it(
    engine: FakeEngine,
) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    engine.pages[session.target_id].update(url="https://shop.example/", title="Shop")
    host.note_focus(session.session_id, "closed-popup")

    info = await host.session_info(session.session_id)

    assert (info.url, info.title) == ("https://shop.example/", "Shop")


@pytest.mark.unit
async def test_session_info_with_no_page_open_names_none(engine: FakeEngine) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    engine.pages.clear()

    info = await host.session_info(session.session_id)

    assert (info.url, info.title) == (None, None)


@pytest.mark.unit
async def test_a_page_in_front_that_closes_gives_way_to_the_one_before_it(
    engine: FakeEngine,
) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    second = engine.open_page(session.context_id, url="https://two.example/")
    third = engine.open_page(session.context_id, url="https://three.example/")
    unseen = engine.open_page(session.context_id, url="https://unseen.example/")

    assert await host.focused_target_id(session) == session.target_id
    host.note_focus(session.session_id, second)
    host.note_focus(session.session_id, third)
    assert await host.focused_target_id(session) == third
    del engine.pages[third]
    assert await host.focused_target_id(session) == second
    del engine.pages[second]
    assert await host.focused_target_id(session) == session.target_id
    del engine.pages[session.target_id]
    assert await host.focused_target_id(session) == unseen
    del engine.pages[unseen]
    assert await host.focused_target_id(session) is None


@pytest.mark.unit
async def test_a_focus_move_wakes_whoever_watches_once(engine: FakeEngine) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    watched = session.focus_moved

    host.note_focus(session.session_id, session.target_id)
    assert not watched.is_set()
    host.note_focus(session.session_id, "other")

    assert watched.is_set()
    assert not session.focus_moved.is_set()
    host.note_focus("ghost", "other")


@pytest.mark.unit
async def test_healthz_is_a_round_trip_on_the_serving_engine() -> None:
    stub = StubEngine()
    host = make_host(stub)
    assert await host.healthz() == HealthResponse(
        ok=True, sessions=0, engine_up=True, cdp_responsive=True
    )
    stub.answers = False
    assert (await host.healthz()).ok is False
    host._engine = None
    assert await host.healthz() == HealthResponse(
        ok=False, sessions=0, engine_up=False, cdp_responsive=False
    )


@pytest.mark.unit
async def test_a_navigation_is_timed_only_when_one_was_started(
    engine: FakeEngine,
) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)

    host.note_navigation_finished(session.session_id)
    assert session.metrics.navigation_count == 0
    host.note_navigation_started(session.session_id)
    host.note_navigation_finished(session.session_id)
    host.note_page_created(session.session_id)

    assert session.metrics.navigation_count == 1
    assert session.metrics.page_count == 2
    for hook in (
        host.note_navigation_started,
        host.note_navigation_finished,
        host.note_page_created,
    ):
        hook("ghost")


@pytest.mark.unit
async def test_stop_releases_every_session_timer_and_engine(engine: FakeEngine) -> None:
    stub = StubEngine()
    host = make_host(stub, mux=engine)
    session = await host.create_context(None)
    lease = cast(Any, session.lease)

    await host.stop()

    assert lease.cancelled()
    assert stub.shutdowns == [True]
    assert host._engine is None


@pytest.mark.unit
async def test_a_dispose_logs_the_lost_login_when_the_dump_fails(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    engine.send_error = CdpCommandError({"message": "gone"})
    error = MagicMock()
    monkeypatch.setattr(log, "error", error)

    with pytest.raises(CdpCommandError):
        await host.dispose_context(session.session_id)

    assert error.call_args.kwargs["error_type"] == "StorageDumpFailed"


@pytest.mark.unit
async def test_a_failed_context_dispose_is_warned_about_and_the_connection_still_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mux = FakeMux({"Target.attachToTarget": {}, "Target.createTarget": {"targetId": "t"}})
    host = make_host(mux=mux)
    session = await host.create_context(None)
    mux.send_error = CdpCommandError({"message": "no such context"})
    warning = MagicMock()
    monkeypatch.setattr(log, "warning", warning)

    await host._end_session(session, HostSessionEnd.DISPOSED)

    assert warning.call_args.kwargs["error_type"] == "CdpCommandError"
    assert mux.closed


@pytest.mark.unit
async def test_an_engine_that_launches_for_the_host_is_supervised_until_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = StubEngine()
    launcher = Launcher(stub)
    host = make_host(launch=launcher)
    await host.start()
    supervisor = host._supervisors[as_engine(stub)]

    await host._stop_engine(as_engine(stub))
    await asyncio.gather(supervisor, return_exceptions=True)

    assert supervisor.cancelled()
    assert as_engine(stub) not in host._supervisors


@pytest.mark.unit
async def test_resource_sampling_needs_a_session_and_a_sampler(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = StubEngine()
    host = make_host(stub, mux=engine)
    session = await host.create_context(None)
    taken = session.metrics.memory_mb.count

    stub.sampler.sample = MagicMock(return_value=None)
    await host.sample_resources(session.session_id)
    monkeypatch.setattr(stub, "sampler", None)
    await host.sample_resources(session.session_id)
    await host.sample_resources("ghost")

    assert session.metrics.memory_mb.count == taken


@pytest.mark.unit
async def test_a_create_through_an_attach_the_engine_never_answers_fails_as_unresponsive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mux = FakeMux({"Target.createTarget": {"targetId": "t"}})
    mux.hang_on = "Target.attachToTarget"
    monkeypatch.setattr(host_mod, "BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS", 0.01)
    host = make_host(mux=mux)

    with pytest.raises(CDPTimeoutError):
        await host.create_context(None)
    assert host._pending_slots == 0


@pytest.mark.unit
async def test_the_launch_hands_the_learned_user_agent_to_the_next_launch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launch = AsyncMock(return_value=(as_engine(StubEngine()), "Mozilla Chrome/1"))
    host = make_host(launch=launch)

    await host._launch()
    await host._launch()

    assert launch.await_args_list[1].args[2] == "Mozilla Chrome/1"
    await host.stop()


# --- what the host reports about itself, and the small contracts behind it ---


class _Log:
    """Records the host's log calls, so what an operator reads is pinned by its fields."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, level: str) -> Any:
        def record(*args: Any, **kwargs: Any) -> None:
            self.calls.append((level, args, kwargs))

        return record

    def of(self, level: str) -> list[tuple[tuple[Any, ...], dict[str, Any]]]:
        return [(args, kwargs) for lvl, args, kwargs in self.calls if lvl == level]


@pytest.fixture
def host_log(monkeypatch: pytest.MonkeyPatch) -> _Log:
    recorder = _Log()
    monkeypatch.setattr(host_mod, "log", recorder)
    return recorder


class _Spawned(list[str]):
    """The background work the host spawned, by name, and the tasks running it."""

    def __init__(self) -> None:
        super().__init__()
        self.tasks: list[asyncio.Task[None]] = []

    async def settled(self, session: HostSession) -> None:
        """Return once the session's connection watch and everything it spawned have run."""
        await asyncio.gather(
            cast(asyncio.Task[None], session.connection_watch), return_exceptions=True
        )
        await asyncio.gather(*self.tasks)


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> _Spawned:
    record = _Spawned()

    def _spawn(operation: str, coro: Any) -> Any:
        record.append(operation)
        task = spawn_logged_task(operation, coro)
        record.tasks.append(task)
        return task

    monkeypatch.setattr(host_mod, "spawn_logged_task", _spawn)
    return record


@pytest.mark.unit
async def test_a_fresh_host_has_not_failed_and_launches_with_nothing_learned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launch = AsyncMock(return_value=(as_engine(StubEngine()), None))
    host = make_host(launch=launch)

    await host._launch()

    assert host.failed is False
    assert last_await(launch).args == (browser_host_settings.BROWSER_ENGINE, None, None, None)
    await host.stop()


@pytest.mark.unit
async def test_a_create_opens_its_context_on_the_serving_engine_and_says_so(
    engine: FakeEngine, host_log: _Log
) -> None:
    host = make_host(mux=engine)

    session = await host.create_context(None)

    assert engine.urls == [FAKE_ROOT_WS_URL]
    assert engine.params_for("Target.createBrowserContext") == [{"disposeOnDetach": True}]
    assert engine.pages[session.target_id]["url"] == "about:blank"
    assert session.metrics.memory_mb.count == 1
    assert len(session.cdp_token) >= 43
    assert len(session.live_token) >= 43
    assert ({"browser": {"session_id": session.session_id, "operation": "create"}},) in [
        (kwargs,) for args, kwargs in host_log.of("set")
    ]
    engine.emit({"method": "Page.frameNavigated", "sessionId": session.page_session, "params": {}})


@pytest.mark.unit
async def test_a_create_with_no_engine_says_which_way_it_failed() -> None:
    host = BrowserHost(on_fatal=MagicMock())

    with pytest.raises(EngineUnresponsiveError) as refused:
        await host.create_context(None)

    assert refused.value.args == ("no browser engine is serving",)


@pytest.mark.unit
async def test_two_creates_in_flight_keep_their_engine_busy_until_both_are_done(
    engine: FakeEngine,
) -> None:
    stub = StubEngine()
    host = make_host(stub, mux=engine)
    engine.hang_on = "Target.createBrowserContext"
    first = asyncio.create_task(host.create_context(None))
    second = asyncio.create_task(host.create_context(None))
    await engine.until_hanging(2)

    first.cancel()
    await asyncio.gather(first, return_exceptions=True)

    assert host._engine_idle(as_engine(stub)) is False
    second.cancel()
    await asyncio.gather(second, return_exceptions=True)
    assert host._engine_idle(as_engine(stub)) is True


@pytest.mark.unit
async def test_a_session_ending_reports_how_with_its_metrics(
    engine: FakeEngine, host_log: _Log, monkeypatch: pytest.MonkeyPatch, spawned: _Spawned
) -> None:
    monkeypatch.setattr(host_mod, "BROWSER_SESSION_LEASE_SECONDS", 0.0)
    host = make_host(mux=engine)
    session = await host.create_context(None)
    await asyncio.wait_for(engine.wait_closed(), 1.0)
    await spawned.settled(session)

    assert spawned == ["browser_session_lease_expired"]
    assert {"browser": {"session_id": session.session_id, "operation": "lease_expired"}} in [
        kwargs for _, kwargs in host_log.of("set")
    ]
    [(args, kwargs)] = host_log.of("set_ns")
    assert args == ("browser",)
    assert kwargs["metrics"]["page_count"] == 1


@pytest.mark.unit
async def test_a_dispose_is_not_mistaken_for_a_lost_connection(
    engine: FakeEngine, spawned: _Spawned
) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)

    await host.dispose_context(session.session_id)
    await spawned.settled(session)

    assert spawned == []


@pytest.mark.unit
async def test_a_dropped_connection_ends_its_session_as_lost(
    engine: FakeEngine, host_log: _Log, spawned: _Spawned
) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)

    await engine.close()
    await spawned.settled(session)

    assert spawned == ["browser_session_connection_lost"]
    assert {"browser": {"session_id": session.session_id, "operation": "connection_lost"}} in [
        kwargs for _, kwargs in host_log.of("set")
    ]


@pytest.mark.unit
async def test_a_stopping_host_does_not_treat_its_closing_connections_as_lost(
    engine: FakeEngine, spawned: _Spawned
) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    watch = cast(asyncio.Task[None], session.connection_watch)

    host._stopping.set()
    await engine.close()
    await spawned.settled(session)

    assert spawned == []
    assert watch.done()


@pytest.mark.unit
async def test_stop_cancels_every_sessions_connection_watch(engine: FakeEngine) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    watch = cast(asyncio.Task[None], session.connection_watch)

    await host.stop()
    await asyncio.gather(watch, return_exceptions=True)

    assert watch.cancelled()


@pytest.mark.unit
async def test_a_failed_engine_is_reported_with_why_and_how_many_sessions_it_took(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch, host_log: _Log
) -> None:
    first, second = StubEngine(), StubEngine()
    launcher = Launcher(first, second)
    host = make_host(launch=launcher, mux=engine)
    await host.start()
    await host.create_context(None)

    supervisor = host._supervisors[as_engine(first)]
    first.fail(EngineExit.STOPPED_ANSWERING)
    await supervisor

    [(args, kwargs)] = host_log.of("error")
    assert "engine failed" in args[0]
    assert kwargs == {
        "error_type": "EngineExit",
        "browser": {"operation": "engine_failed", "reason": "stopped_answering"},
    }
    assert {"browser": {"operation": "engine_relaunched", "dead_sessions": 1}} in [
        kwargs for _, kwargs in host_log.of("set")
    ]
    await host.stop()


@pytest.mark.unit
async def test_a_relaunch_that_fails_is_reported_before_the_host_gives_up(
    monkeypatch: pytest.MonkeyPatch, host_log: _Log
) -> None:
    first = StubEngine()
    launcher = Launcher(first)
    host = make_host(launch=launcher)
    await host.start()

    supervisor = host._supervisors[as_engine(first)]
    first.fail()
    await supervisor

    relaunch = host_log.of("error")[-1]
    assert "could not be relaunched" in relaunch[0][0]
    assert relaunch[1] == {"error_type": "IndexError"}


@pytest.mark.unit
async def test_a_retiring_engine_that_fails_is_forgotten(monkeypatch: pytest.MonkeyPatch) -> None:
    serving, retiring = StubEngine(), StubEngine()
    host = make_host(serving)
    host._retiring.add(as_engine(retiring))

    await host._engine_lost(as_engine(retiring))

    assert host._retiring == set()
    assert retiring.shutdowns == [False]
    assert host._engine is as_engine(serving)


@pytest.mark.unit
async def test_a_retiring_engine_keeps_running_while_any_of_its_sessions_remain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    retiring = StubEngine()
    host = make_host(retiring)
    one = await host.create_context(None)
    two = await host.create_context(None)
    host._engine = as_engine(StubEngine())
    host._retiring.add(as_engine(retiring))

    await host.dispose_context(one.session_id)
    assert retiring.shutdowns == []
    await host.dispose_context(two.session_id)

    assert retiring.shutdowns == [True]


@pytest.mark.unit
async def test_a_replacement_and_its_failure_are_each_reported(
    monkeypatch: pytest.MonkeyPatch, host_log: _Log
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE_RECYCLE_MB", 1000)
    old = StubEngine(memory_mb=1600.4)
    launcher = Launcher(old, StubEngine())
    host = make_host(launch=launcher)
    await host.start()

    await host.dispose_context(await _session_on(host))

    [(args, kwargs)] = host_log.of("warning")
    assert "replaced over its memory limit" in args[0]
    assert kwargs == {"browser": {"operation": "recycle", "memory_mb": 1600, "limit_mb": 1000}}

    host_log.calls.clear()
    host._engine = as_engine(StubEngine(memory_mb=2000.0))
    await host.dispose_context(await _session_on(host))
    [(args, kwargs)] = host_log.of("error")
    assert "replacement failed to launch" in args[0]
    assert kwargs == {"error_type": "IndexError"}
    await host.stop()


@pytest.mark.unit
async def test_the_launch_names_the_configured_engine_and_the_resolved_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launch = AsyncMock(return_value=(as_engine(StubEngine()), "UA"))
    host = make_host(launch=launch)
    chrome = ChromiumBinary(path="/opt/chrome", fortress=False)
    host._chromium = chrome
    host._user_agent = "Earlier UA"

    await host._launch()

    assert last_await(launch).args == (
        browser_host_settings.BROWSER_ENGINE,
        chrome,
        "Earlier UA",
        None,
    )
    await host.stop()


@pytest.mark.unit
async def test_the_ceiling_counts_creates_still_in_flight(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_MAX_SESSIONS", 3)
    host = make_host(mux=engine)
    await host.create_context(None)
    engine.hang_on = "Target.createBrowserContext"
    in_flight = [asyncio.create_task(host.create_context(None)) for _ in range(2)]
    await engine.until_hanging(2)

    with pytest.raises(AtCapacityError) as refused:
        await host.create_context(None)

    assert (refused.value.sessions, refused.value.pending) == (1, 2)
    for task in in_flight:
        task.cancel()
    await asyncio.gather(*in_flight, return_exceptions=True)


@pytest.mark.unit
async def test_a_short_admission_wait_still_admits_once_a_session_ends(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_MAX_SESSIONS", 1)
    monkeypatch.setattr(host_mod, "_ADMISSION_WAIT_SECONDS", 0.9)
    probe = AdmissionProbe()
    host = make_host(mux=engine, memory=probe)
    first = await host.create_context(None)
    waiting = asyncio.create_task(host.create_context(None))
    await probe.until_asked(2)

    await host.dispose_context(first.session_id)

    assert host.get((await asyncio.wait_for(waiting, 1.0)).session_id) is not None


@pytest.mark.unit
async def test_only_this_contexts_pages_are_ever_streamed(engine: FakeEngine) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    foreign = engine.open_page("someone-else", url="https://theirs.example/")
    host.note_focus(session.session_id, foreign)
    del engine.pages[session.target_id]

    assert await host.focused_target_id(session) is None


@pytest.mark.unit
async def test_session_info_is_its_whole_view_inside_the_liveness_budget(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = StubEngine()
    host = make_host(stub, mux=engine)
    session = await host.create_context(None)
    engine.pages[session.target_id].update(url="https://x.example/", title="X")

    info = await host.session_info(session.session_id)

    assert info == SessionInfo(
        session_id=session.session_id, live=True, url="https://x.example/", title="X"
    )
    assert stub.asked_within == [BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS]

    await engine.close()
    assert (await host.session_info(session.session_id)).live is False


@pytest.mark.unit
async def test_an_unresponsive_engine_names_the_session_asked_about(engine: FakeEngine) -> None:
    stub = StubEngine()
    host = make_host(stub, mux=engine)
    session = await host.create_context(None)
    stub.answers = False

    with pytest.raises(EngineUnresponsiveError) as refused:
        await host.session_info(session.session_id)

    assert refused.value.args == (session.session_id,)
    stub.is_alive = False
    with pytest.raises(EngineUnresponsiveError) as down:
        await host.dispose_context(session.session_id)
    assert down.value.args == (session.session_id,)
    with pytest.raises(SessionNotFoundError) as missing:
        await host.dispose_context("ghost")
    assert missing.value.args == ("ghost",)


@pytest.mark.unit
async def test_healthz_asks_within_its_own_budget() -> None:
    stub = StubEngine()

    await make_host(stub).healthz()

    assert stub.asked_within == [5.0]


@pytest.mark.unit
async def test_a_page_whose_meta_cannot_be_read_is_reported_without_one(
    monkeypatch: pytest.MonkeyPatch, host_log: _Log
) -> None:
    mux = FakeMux({"Target.createTarget": {"targetId": "t"}})
    host = make_host(mux=mux)
    session = await host.create_context(None)

    mux.send_error = CdpCommandError({"message": "gone"})
    assert await host._focused_page_meta(session) == (None, None)

    [(args, kwargs)] = host_log.of("warning")
    assert "page meta unread" in args[0]
    assert kwargs == {"error_type": "CdpCommandError"}


@pytest.mark.unit
async def test_a_lost_login_and_a_failed_context_dispose_are_each_reported(
    engine: FakeEngine, host_log: _Log
) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    engine.send_error = CdpCommandError({"message": "gone"})

    with pytest.raises(CdpCommandError):
        await host.dispose_context(session.session_id)

    [(warning_args, warning_kwargs)] = host_log.of("warning")
    assert "context dispose failed" in warning_args[0]
    assert warning_kwargs == {"error_type": "CdpCommandError"}
    [(error_args, _)] = host_log.of("error")
    assert "without saving its storage state" in error_args[0]


@pytest.mark.unit
async def test_a_page_too_busy_to_say_where_it_is_reads_as_nowhere_inside_the_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mux = FakeMux({"Target.createTarget": {"targetId": "t"}})
    host = make_host(mux=mux)
    session = await host.create_context(None)
    mux.hang_on = "Target.getTargetInfo"
    monkeypatch.setattr(host_mod, "BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS", 0.01)

    assert await asyncio.wait_for(host._focused_page_meta(session), 1.0) == (None, None)


@pytest.mark.unit
async def test_only_a_page_the_opener_just_opened_comes_to_the_front(engine: FakeEngine) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    earlier = engine.open_page(
        session.context_id, url="https://a.example/", opener=session.target_id
    )
    engine.open_page(session.context_id, url="https://b.example/")
    popup = engine.open_page(session.context_id, url="https://c.example/", opener=session.target_id)

    await host.follow_opened(session, session.target_id, {session.target_id, earlier})

    assert session.focused_target_id == popup


@pytest.mark.unit
async def test_a_popup_chrome_blocked_leaves_the_user_where_they_are(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(host_mod, "_OPENED_PAGE_POLL_SECONDS", 0)
    host = make_host(mux=engine)
    session = await host.create_context(None)

    await host.follow_opened(session, session.target_id, {session.target_id})

    assert session.focused_target_id == session.target_id


@pytest.mark.unit
async def test_gaia_gets_its_own_page_back_in_front(engine: FakeEngine) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    popup = engine.open_page(session.context_id, url="https://c.example/")
    await host.give_browser(session, BrowserHolder.USER)
    host.note_focus(session.session_id, popup)
    # A second hand-over of a browser the user already holds does not make their page GAIA's.
    await host.give_browser(session, BrowserHolder.USER)

    await host.give_browser(session, BrowserHolder.AGENT)

    assert session.focused_target_id == session.target_id
    assert session.fit.user_holds is False
    host.note_focus(session.session_id, popup)
    await host.give_browser(session, BrowserHolder.AGENT)
    assert session.focused_target_id == popup


@pytest.mark.unit
async def test_the_pages_in_front_before_are_remembered_in_the_order_they_were(
    engine: FakeEngine,
) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    second, third, fourth = (
        engine.open_page(session.context_id, url=f"https://{name}.example/") for name in "234"
    )
    for page in (second, third, second, fourth):
        host.note_focus(session.session_id, page)

    for closing, then in ((fourth, second), (second, third)):
        del engine.pages[closing]
        assert await host.focused_target_id(session) == then


@pytest.mark.unit
async def test_a_page_list_that_never_comes_leaves_the_session_without_a_page_named(
    engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = make_host(mux=engine)
    session = await host.create_context(None)
    monkeypatch.setattr(host_mod, "BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS", 0.01)
    engine.hang_on = "Target.getTargets"

    assert await asyncio.wait_for(host._focused_page_meta(session), 1) == (None, None)


@pytest.mark.unit
async def test_a_new_session_opens_on_gaias_own_screen_whoever_drives_another(
    engine: FakeEngine,
) -> None:
    """Chrome opens a window on the screen used last: another user's phone made this one 854 px wide."""
    stub = StubEngine(kind=BrowserEngine.CHROMIUM)
    stub.has_screens = True
    host = make_host(stub, mux=engine)

    session = await host.create_context(None)

    page = engine.pages[session.target_id]
    assert page["bounds"] == {"left": 0, "top": 0, "width": 1280, "height": 800}
    assert page["metrics"]["deviceScaleFactor"] == 1
    await host.stop()


# --- a session nobody uses sleeps ---


@pytest.mark.unit
async def test_a_chromium_session_sleeps_when_unused_and_counts_requests_without_keeping_bodies(
    engine: FakeEngine,
) -> None:
    host = make_host(StubEngine(kind=BrowserEngine.CHROMIUM), mux=engine)

    session = await host.create_context(None)

    assert session.sleeper is not None
    assert engine.before_write == session.sleeper._before_write
    assert engine.pages[session.target_id]["network"] == {
        "maxTotalBufferSize": 0,
        "maxResourceBufferSize": 0,
    }
    await host.stop()


@pytest.mark.unit
async def test_the_page_sessions_own_requests_reach_its_sleeper(engine: FakeEngine) -> None:
    host = make_host(StubEngine(kind=BrowserEngine.CHROMIUM), mux=engine)
    session = await host.create_context(None)
    assert session.sleeper is not None

    engine.emit(
        {
            "method": "Network.requestWillBeSent",
            "sessionId": session.page_session,
            "params": {"requestId": "r1"},
        }
    )

    assert session.sleeper._requests == {"r1"}
    await host.stop()


@pytest.mark.unit
async def test_an_obscura_session_never_sleeps_and_can_still_run_cells_and_be_watched(
    engine: FakeEngine,
) -> None:
    host = make_host(StubEngine(kind=BrowserEngine.OBSCURA), mux=engine)

    session = await host.create_context(None)

    assert session.sleeper is None
    assert "Network.enable" not in engine.methods
    host.note_cell(session.session_id, 60)
    with session.watched():
        pass


@pytest.mark.unit
async def test_a_running_cell_reaches_its_own_sessions_sleeper() -> None:
    host = make_host(StubEngine(kind=BrowserEngine.CHROMIUM))
    session, other = await host.create_context(None), await host.create_context(None)
    session.sleeper, other.sleeper = MagicMock(), MagicMock()

    host.note_cell(session.session_id, 135)

    session.sleeper.note_cell.assert_called_once_with(135)
    other.sleeper.note_cell.assert_not_called()
    with pytest.raises(SessionNotFoundError):
        host.note_cell("gone", 135)


@pytest.mark.unit
@pytest.mark.parametrize("how", ["disposed", "connection lost", "engine failed", "host stopped"])
async def test_however_a_session_ends_its_pages_are_woken_first(
    engine: FakeEngine, spawned: _Spawned, how: str
) -> None:
    stub = StubEngine(kind=BrowserEngine.CHROMIUM)
    host = make_host(stub, mux=engine)
    session = await host.create_context(None)
    assert session.sleeper is not None
    session.sleeper.close()
    woken_before_the_engine_stopped: list[bool] = []
    session.sleeper = MagicMock(
        close=MagicMock(side_effect=lambda: woken_before_the_engine_stopped.append(stub.alive))
    )

    if how == "disposed":
        await host.dispose_context(session.session_id)
    elif how == "connection lost":
        await engine.close()
        await spawned.settled(session)
    elif how == "engine failed":
        await host._engine_lost(as_engine(stub))
    else:
        await host.stop()

    assert woken_before_the_engine_stopped == [True]


# --- a crashed page comes back ---


async def _host_with_crashable_page(engine: FakeEngine) -> tuple[BrowserHost, StubEngine]:
    stub = StubEngine(kind=BrowserEngine.CHROMIUM)
    host = make_host(mux=engine, launch=Launcher(stub))
    await host._launch()
    host._engine = as_engine(stub)
    return host, stub


def _crash(stub: StubEngine, target_id: str, **info: object) -> None:
    """Report target_id's crash on the engine's root connection, where info is what it says of it."""
    stub.root_mux.responses["Target.getTargetInfo"] = {
        "targetInfo": {"targetId": target_id, "type": "page", **info}
    }
    stub.root_mux.emit(
        {"method": "Target.targetCrashed", "params": {"targetId": target_id, "status": "crashed"}}
    )


async def _recovered(before: set[asyncio.Task[object]]) -> None:
    async with asyncio.timeout(2):
        await asyncio.gather(*(asyncio.all_tasks() - before - {asyncio.current_task()}))


@pytest.mark.unit
async def test_a_crashed_page_is_opened_again_and_left_blank_when_it_crashes_again_at_once(
    engine: FakeEngine,
) -> None:
    host, stub = await _host_with_crashable_page(engine)
    session = await host.create_context(None)
    url = "https://shop.example/cart"

    opened: list[object] = []
    for _ in range(2):
        before = asyncio.all_tasks()
        _crash(stub, session.target_id, url=url, browserContextId=session.context_id)
        await _recovered(before)
        opened = [*engine.params_for("Page.navigate")]

    assert opened == [{"url": url}, {"url": "about:blank"}]
    assert "Page.reload" not in engine.methods
    assert host.get(session.session_id) is session
    await host.stop()


@pytest.mark.unit
@pytest.mark.parametrize(
    "info", [{"browserContextId": "another"}, {"type": "worker"}], ids=["no session's", "a worker"]
)
async def test_a_crash_that_is_not_a_sessions_page_opens_nothing(
    engine: FakeEngine, info: dict[str, object]
) -> None:
    host, stub = await _host_with_crashable_page(engine)
    session = await host.create_context(None)

    before = asyncio.all_tasks()
    _crash(
        stub,
        session.target_id,
        **{"url": "https://a.example/", "browserContextId": session.context_id, **info},
    )
    await _recovered(before)

    assert "Page.navigate" not in engine.methods
    await host.stop()
