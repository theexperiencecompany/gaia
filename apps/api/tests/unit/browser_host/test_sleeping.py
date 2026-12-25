"""When a session's page processes are stopped and woken, on a simulated clock."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Coroutine
import os
import selectors
import subprocess
import sys
from typing import Any, cast
from unittest.mock import patch

import psutil
import pytest

from app.browser_host.cdp_mux import CdpCommandError, CdpConnectionClosed, CdpMux, CDPTimeoutError
from app.browser_host.page_processes import PageProcessUnknown
from app.browser_host.sleeping import PageSleeper
from app.constants.browser import (
    BROWSER_SLEEP_IN_USE_CHECK_SECONDS,
    BROWSER_SLEEP_LOADING_SECONDS,
    BROWSER_SLEEP_PROCESSES_SECONDS,
    BROWSER_SLEEP_QUIET_SECONDS,
)
from tests.unit.browser_host.conftest import FakeMux

pytestmark = pytest.mark.unit

_QUIET = BROWSER_SLEEP_QUIET_SECONDS
_LOADING = BROWSER_SLEEP_LOADING_SECONDS
_TICK = 0.01
_ACTION: dict[str, Any] = {"method": "Input.dispatchMouseEvent", "params": {"type": "mousePressed"}}
_READ: dict[str, Any] = {"method": "Page.captureScreenshot"}


class _InstantSelector(selectors.DefaultSelector):
    """Moves the loop's clock by however long it would have waited, instead of waiting."""

    now = 0.0

    def select(self, timeout: float | None = None) -> list[Any]:
        ready = super().select(0)
        if not ready and timeout:
            self.now += timeout
        return ready


class _SimulatedLoop(asyncio.SelectorEventLoop):
    def __init__(self) -> None:
        self._clock = _InstantSelector()
        super().__init__(self._clock)

    def time(self) -> float:
        return self._clock.now


class _Process:
    """A page process that records whether it is stopped."""

    def __init__(self, *, gone: bool = False) -> None:
        self.stopped = False
        self.gone = gone

    def suspend(self) -> None:
        if self.gone:
            raise psutil.NoSuchProcess(1)
        self.stopped = True

    def resume(self) -> None:
        if self.gone:
            raise psutil.NoSuchProcess(1)
        self.stopped = False


class _Session:
    """A sleeper over a fake connection and the processes its lookup finds."""

    def __init__(self) -> None:
        self.mux = FakeMux()
        self.page = _Process()
        self.found = [self.page]
        self.lookups = 0
        self.on_lookup: Callable[[], Awaitable[None]] | None = None
        self.sleeper = PageSleeper(cast(CdpMux, self.mux), self._find)
        self.sleeper.start()

    async def _find(self) -> list[psutil.Process]:
        self.lookups += 1
        if self.on_lookup is not None:
            await self.on_lookup()
        return cast(list[psutil.Process], self.found)

    def event(self, method: str, **params: object) -> None:
        self.sleeper.note_page_event({"method": method, "params": params})


def _simulated(scenario: Callable[[_Session], Coroutine[Any, Any, None]]) -> Callable[[], None]:
    """Run an async test on the simulated clock with a started session, closed afterwards."""

    def run() -> None:
        async def body() -> None:
            session = _Session()
            try:
                await scenario(session)
            finally:
                session.sleeper.close()

        with asyncio.Runner(loop_factory=_SimulatedLoop) as runner:
            runner.run(body())

    return run


@_simulated
async def test_a_session_nobody_uses_sleeps_once_it_has_been_quiet(session: _Session) -> None:
    await asyncio.sleep(_QUIET - _TICK)
    assert not session.page.stopped

    await asyncio.sleep(2 * _TICK)
    assert session.page.stopped
    assert session.sleeper.asleep


@_simulated
async def test_a_command_wakes_the_pages_before_it_is_written(session: _Session) -> None:
    await asyncio.sleep(_QUIET + _TICK)
    assert session.page.stopped

    await session.mux.before_write(_ACTION)

    assert not session.page.stopped
    await asyncio.sleep(_QUIET + _TICK)
    assert session.page.stopped


@pytest.mark.parametrize("method", ["Target.getTargets", "Target.getTargetInfo"])
def test_a_question_the_browser_answers_itself_neither_wakes_the_page_nor_keeps_it_up(
    method: str,
) -> None:
    @_simulated
    async def scenario(session: _Session) -> None:
        await asyncio.sleep(_QUIET - _TICK)
        await session.mux.before_write({"method": method})
        await asyncio.sleep(2 * _TICK)
        assert session.page.stopped

        await session.mux.before_write({"method": method})

        assert session.page.stopped

    scenario()


@pytest.mark.parametrize(
    "read",
    [
        _READ,
        {"method": "Runtime.evaluate", "params": {"expression": "1", "throwOnSideEffect": True}},
        {"method": "Runtime.callFunctionOn", "params": {"throwOnSideEffect": True}},
    ],
)
def test_a_page_that_was_only_read_sleeps_again_as_soon_as_it_has_answered(
    read: dict[str, Any],
) -> None:
    @_simulated
    async def scenario(session: _Session) -> None:
        await asyncio.sleep(_QUIET + _TICK)
        await session.mux.before_write(read)
        session.mux.owes_reply = True
        await asyncio.sleep(3 * _QUIET)
        assert not session.page.stopped

        session.mux.owes_reply = False
        await asyncio.sleep(BROWSER_SLEEP_IN_USE_CHECK_SECONDS + _TICK)
        assert session.page.stopped

    scenario()


@pytest.mark.parametrize(
    "action",
    [
        _ACTION,
        {"method": "Page.navigate", "params": {"url": "https://a.example/"}},
        {"method": "Runtime.evaluate", "params": {"expression": "button.click()"}},
        {"method": "A.commandNobodyListed"},
    ],
)
def test_a_read_does_not_cut_short_the_time_a_page_has_to_react_to_an_action(
    action: dict[str, Any],
) -> None:
    @_simulated
    async def scenario(session: _Session) -> None:
        await asyncio.sleep(_QUIET + _TICK)
        await session.mux.before_write(action)
        await session.mux.before_write(_READ)
        await asyncio.sleep(_QUIET - _TICK)
        assert not session.page.stopped
        await asyncio.sleep(2 * _TICK)
        assert session.page.stopped

    scenario()


@_simulated
async def test_a_cell_that_only_read_lets_the_page_sleep_once_it_ends(session: _Session) -> None:
    session.sleeper.note_cell(60)
    await session.mux.before_write(_READ)
    await asyncio.sleep(3 * _QUIET)
    assert not session.page.stopped

    session.sleeper.note_cell(0)
    await asyncio.sleep(_TICK)
    assert session.page.stopped


@_simulated
async def test_a_woken_page_catches_up_once_in_each_session_before_its_first_command(
    session: _Session,
) -> None:
    await session.mux.before_write({**_READ, "sessionId": "agent"})
    assert session.mux.caught_up == []

    for wake in range(1, 3):
        await asyncio.sleep(_QUIET + _TICK)
        assert session.page.stopped
        await session.mux.before_write({"method": "Target.activateTarget"})
        for cdp_session in ("agent", "agent", "host"):
            await session.mux.before_write({**_READ, "sessionId": cdp_session})
        assert session.mux.caught_up == ["agent", "host"] * wake


@_simulated
async def test_a_page_woken_for_a_cell_still_catches_up_before_the_cells_first_command(
    session: _Session,
) -> None:
    await asyncio.sleep(_QUIET + _TICK)
    session.sleeper.note_cell(60)

    await session.mux.before_write({**_READ, "sessionId": "agent"})

    assert session.mux.caught_up == ["agent"]


@_simulated
async def test_a_session_owed_a_reply_stays_awake(session: _Session) -> None:
    session.mux.owes_reply = True
    await asyncio.sleep(10 * _LOADING)
    assert not session.page.stopped

    session.mux.owes_reply = False
    await asyncio.sleep(_QUIET + _TICK)
    assert session.page.stopped


@_simulated
async def test_a_page_waiting_on_its_server_sleeps_only_after_the_answer(session: _Session) -> None:
    session.event("Network.requestWillBeSent", requestId="r1")
    await asyncio.sleep(_QUIET + 1)
    assert not session.page.stopped

    session.event("Network.loadingFinished", requestId="r1")
    await asyncio.sleep(_QUIET - _TICK)
    assert not session.page.stopped
    await asyncio.sleep(2 * _TICK)
    assert session.page.stopped


@_simulated
async def test_a_request_that_never_ends_holds_the_page_awake_only_so_long(
    session: _Session,
) -> None:
    session.event("Network.requestWillBeSent", requestId="poll")
    await asyncio.sleep(_LOADING - _TICK)
    assert not session.page.stopped
    await asyncio.sleep(2 * _TICK)
    assert session.page.stopped


@_simulated
async def test_a_failed_request_no_longer_holds_the_page_awake(session: _Session) -> None:
    session.event("Network.requestWillBeSent", requestId="r1")
    session.event("Network.loadingFailed", requestId="r1")
    await asyncio.sleep(_QUIET + _TICK)
    assert session.page.stopped


@_simulated
async def test_a_navigation_forgets_the_left_pages_requests_but_not_its_own(
    session: _Session,
) -> None:
    session.event("Network.requestWillBeSent", requestId="old")
    session.event("Network.requestWillBeSent", requestId="doc")
    session.event("Page.frameNavigated", frame={"loaderId": "doc"})
    await asyncio.sleep(_QUIET + 1)
    assert not session.page.stopped

    session.event("Network.loadingFinished", requestId="doc")
    await asyncio.sleep(_QUIET + _TICK)
    assert session.page.stopped


@_simulated
async def test_a_frame_navigating_inside_the_page_forgets_nothing(session: _Session) -> None:
    session.event("Network.requestWillBeSent", requestId="r1")
    session.event("Page.frameNavigated", frame={"loaderId": "ad", "parentId": "main"})
    await asyncio.sleep(_QUIET + 1)
    assert not session.page.stopped


@_simulated
async def test_the_page_runs_while_agent_code_does_even_when_it_sends_nothing(
    session: _Session,
) -> None:
    session.sleeper.note_cell(60)
    await asyncio.sleep(59)
    assert not session.page.stopped

    session.sleeper.note_cell(0)
    await asyncio.sleep(_QUIET + _TICK)
    assert session.page.stopped


@_simulated
async def test_a_cell_whose_end_is_never_told_stops_holding_the_page_at_its_limit(
    session: _Session,
) -> None:
    session.sleeper.note_cell(60)
    await asyncio.sleep(60 + _QUIET + _TICK)
    assert session.page.stopped


@_simulated
async def test_the_page_runs_until_the_last_live_viewer_leaves(session: _Session) -> None:
    await asyncio.sleep(_QUIET + _TICK)
    with session.sleeper.watched():
        assert not session.page.stopped
        with session.sleeper.watched():
            pass
        await asyncio.sleep(10 * _LOADING)
        assert not session.page.stopped

    await asyncio.sleep(_QUIET + _TICK)
    assert session.page.stopped


@_simulated
async def test_a_command_during_the_lookup_calls_the_sleep_off(session: _Session) -> None:
    async def used_meanwhile() -> None:
        session.on_lookup = None
        await session.mux.before_write(_ACTION)

    session.on_lookup = used_meanwhile
    await asyncio.sleep(_QUIET + _TICK)
    assert session.lookups == 1
    assert not session.page.stopped

    await asyncio.sleep(_QUIET)
    assert session.page.stopped


async def _sleep_again(session: _Session) -> None:
    await session.mux.before_write(_ACTION)
    await asyncio.sleep(_QUIET + _TICK)
    assert session.page.stopped


@_simulated
async def test_a_page_whose_frames_have_not_changed_is_not_looked_up_again(
    session: _Session,
) -> None:
    for _ in range(3):
        await _sleep_again(session)
    assert session.lookups == 1


@pytest.mark.parametrize("change", ["frameAttached", "frameDetached", "frameNavigated"])
def test_a_page_whose_frames_changed_is_looked_up_again(change: str) -> None:
    @_simulated
    async def scenario(session: _Session) -> None:
        await _sleep_again(session)
        session.event(f"Page.{change}", frame={"loaderId": "ad", "parentId": "main"})
        added = _Process()
        session.found = [session.page, added]
        await _sleep_again(session)
        assert session.lookups == 2
        assert added.stopped

    scenario()


@_simulated
async def test_a_frame_that_changes_during_the_lookup_is_not_missed(session: _Session) -> None:
    async def change() -> None:
        session.on_lookup = None
        session.event("Page.frameAttached")

    session.on_lookup = change
    await _sleep_again(session)
    await _sleep_again(session)
    assert session.lookups == 2


@_simulated
async def test_known_processes_are_looked_up_again_once_old(session: _Session) -> None:
    await _sleep_again(session)
    await asyncio.sleep(BROWSER_SLEEP_PROCESSES_SECONDS)
    await _sleep_again(session)
    assert session.lookups == 2


@pytest.mark.parametrize(
    "failure",
    [
        CdpCommandError({"message": "x"}),
        CDPTimeoutError("x"),
        PageProcessUnknown("ctx"),
        TimeoutError(),
    ],
)
def test_a_failed_lookup_leaves_the_page_awake_says_so_and_is_retried_on_the_next_use(
    failure: Exception,
) -> None:
    @_simulated
    async def scenario(session: _Session) -> None:
        async def fail() -> None:
            raise failure

        session.on_lookup = fail
        with patch("app.browser_host.sleeping.log") as log:
            await asyncio.sleep(10 * _LOADING)
        assert session.lookups == 1
        assert not session.page.stopped
        assert log.warning.call_args.kwargs == {"error_type": type(failure).__name__}

        session.on_lookup = None
        await session.mux.before_write(_ACTION)
        await asyncio.sleep(_QUIET + _TICK)
        assert session.page.stopped

    scenario()


@_simulated
async def test_a_closed_connection_ends_the_watch(session: _Session) -> None:
    async def closed() -> None:
        raise CdpConnectionClosed("closed")

    session.on_lookup = closed
    await asyncio.sleep(_QUIET + _TICK)
    await session.mux.before_write(_ACTION)
    await asyncio.sleep(10 * _LOADING)
    assert session.lookups == 1


@_simulated
async def test_a_process_that_exited_is_skipped_and_the_others_still_stop_and_wake(
    session: _Session,
) -> None:
    session.found = [_Process(gone=True), session.page]
    await asyncio.sleep(_QUIET + _TICK)
    assert session.page.stopped

    exits_asleep = _Process()
    await session.mux.before_write(_ACTION)
    session.found = [exits_asleep, session.page]
    await asyncio.sleep(_QUIET + _TICK)
    exits_asleep.gone = True
    await session.mux.before_write(_ACTION)
    assert not session.page.stopped


@_simulated
async def test_closing_wakes_the_pages_for_good(session: _Session) -> None:
    await asyncio.sleep(_QUIET + _TICK)
    assert session.page.stopped

    session.sleeper.close()
    assert not session.page.stopped
    await asyncio.sleep(10 * _LOADING)
    assert not session.page.stopped


def _next_change(pid: int, kind: int) -> int:
    """Block until the kernel reports a child's next change of state; the loop has nothing else to run."""
    return os.waitpid(pid, kind)[1]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX stop and continue signals")
def test_a_real_process_is_stopped_and_continued() -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    process = psutil.Process(child.pid)

    @_simulated
    async def scenario(session: _Session) -> None:
        session.found = cast(list[_Process], [process])
        await asyncio.sleep(_QUIET + _TICK)
        # The kernel reports the change of state itself, however busy the machine is.
        assert os.WIFSTOPPED(_next_change(child.pid, os.WUNTRACED))
        await session.mux.before_write(_ACTION)
        assert os.WIFCONTINUED(_next_change(child.pid, os.WCONTINUED))

    try:
        scenario()
    finally:
        child.kill()
        child.wait()
