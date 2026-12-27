"""Stops a session's page processes while nobody uses them, so an open page costs no CPU.

They are stopped by signal, not by CDP's freeze: a frozen page sees itself hidden
and stays so, a stopped one sees only a gap, as on a laptop that slept. Every
command that needs the session's pages wakes them first (CdpMux.before_write). Both
the wake and the stop run without awaiting, so no command can land between a check
and its signal.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager, suppress

import psutil

from app.browser_host.cdp_mux import (
    CdpCommandError,
    CdpConnectionClosed,
    CdpFrame,
    CdpMux,
    CDPTimeoutError,
)
from app.browser_host.cdp_shapes import (
    EventHead,
    FrameNavigatedEvent,
    RequestEvent,
    SentCommand,
)
from app.browser_host.page_processes import PageProcessUnknown
from app.constants.browser import (
    BROWSER_SLEEP_IN_USE_CHECK_SECONDS,
    BROWSER_SLEEP_LOADING_SECONDS,
    BROWSER_SLEEP_PROCESSES_SECONDS,
    BROWSER_SLEEP_QUIET_SECONDS,
)
from app.constants.log_tags import LogTag
from shared.py.wide_events import log

#: Answered by the browser itself, so a page sleeps through them: every open browser is asked
#: these six times a minute, by the API's check on it and by the sandbox runner's.
_NEEDS_NO_PAGE = frozenset({"Target.getTargets", "Target.getTargetInfo"})
#: Only read the page, which then has nothing to react to: the half second it would stay awake
#: costs 40 ms of CPU, twice the read.
_READS = frozenset(
    {
        "Accessibility.getFullAXTree",
        "Accessibility.getPartialAXTree",
        "Accessibility.queryAXTree",
        "Accessibility.getChildAXNodes",
        "DOM.getDocument",
        "DOM.describeNode",
        "DOM.querySelector",
        "DOM.querySelectorAll",
        "DOM.resolveNode",
        "DOM.requestNode",
        "DOM.getBoxModel",
        "DOM.getContentQuads",
        "DOM.getNodeForLocation",
        "DOM.getOuterHTML",
        "DOM.getFrameOwner",
        "Page.captureScreenshot",
        "Page.getFrameTree",
        "Page.getLayoutMetrics",
        "Page.getNavigationHistory",
        "Runtime.getProperties",
        "Runtime.releaseObject",
        "Runtime.releaseObjectGroup",
    }
)
_REQUEST_SENT = "Network.requestWillBeSent"
_REQUEST_ENDED = frozenset({"Network.loadingFinished", "Network.loadingFailed"})
_FRAME_NAVIGATED = "Page.frameNavigated"
#: Every way a page gains or loses a process.
_FRAME_CHANGES = frozenset({_FRAME_NAVIGATED, "Page.frameAttached", "Page.frameDetached"})

#: Finds the processes running the session's pages now.
FindProcesses = Callable[[], Awaitable[list[psutil.Process]]]


class PageSleeper:
    """Puts one session's pages to sleep once it goes quiet, and wakes them on its next use."""

    def __init__(self, mux: CdpMux, find: FindProcesses) -> None:
        self._mux = mux
        self._find = find
        self._now = asyncio.get_running_loop().time
        self._last_acted = self._last_loaded = self._now()
        # Counts every use, so one during an attempt to sleep calls the attempt off.
        self._uses = 0
        # Set whenever the time to sleep may have moved.
        self._changed = asyncio.Event()
        self._viewers = 0
        self._cell_until = 0.0
        self._requests: set[str] = set()
        self._stopped: list[psutil.Process] = []
        # How often the pages were woken, and at which wake each CDP session last let its page catch up.
        self._wakes = 0
        self._caught_up: dict[str, int] = {}
        # What the last lookup found, until a frame changes or it grows old.
        self._known: list[psutil.Process] | None = None
        self._known_until = 0.0
        self._task: asyncio.Task[None] | None = None
        mux.before_write = self._before_write

    @property
    def last_happened(self) -> tuple[float, float]:
        """When the page was last acted on and last finished loading something: unchanged, it shows the same."""
        return self._last_acted, self._last_loaded

    @property
    def asleep(self) -> bool:
        """Whether the session's pages are stopped."""
        return bool(self._stopped)

    def start(self) -> None:
        """Begin watching for quiet, until close."""
        self._task = asyncio.create_task(self._run())

    def close(self) -> None:
        """Stop watching and wake the pages: a stopped process ignores a request to exit."""
        if self._task is not None:
            self._task.cancel()
        self._wake()

    async def _before_write(self, frame: CdpFrame) -> None:
        command = SentCommand.model_validate(frame)
        if command.method in _NEEDS_NO_PAGE:
            return
        if command.method not in _READS and not command.params.throw_on_side_effect:
            self._last_acted = self._now()
        self._note_use()
        session = command.session_id
        if session and self._caught_up.get(session, 0) != self._wakes:
            self._caught_up[session] = self._wakes
            await self._mux.catch_up(session)

    def _note_use(self) -> None:
        self._uses += 1
        self._changed.set()
        self._wake()

    def note_cell(self, seconds: float) -> None:
        """Stay awake while the agent's code runs, at most seconds from now; 0 once it has ended.

        A cell may wait on the page without sending it anything (a sleep before a read).
        """
        self._cell_until = self._now() + seconds
        self._note_use()

    @contextmanager
    def watched(self) -> Generator[None]:
        """Stay awake while a person watches the page live."""
        self._viewers += 1
        self._note_use()
        try:
            yield
        finally:
            self._viewers -= 1
            self._note_use()

    def note_page_event(self, frame: CdpFrame) -> None:
        """Track the page's requests in flight, from the host's own page session."""
        method = EventHead.model_validate(frame).method
        if method in _FRAME_CHANGES:
            self._known = None
        if method == _REQUEST_SENT:
            self._requests.add(RequestEvent.model_validate(frame).params.request_id)
        elif method in _REQUEST_ENDED:
            self._requests.discard(RequestEvent.model_validate(frame).params.request_id)
            self._last_loaded = self._now()
            self._changed.set()
        elif method == _FRAME_NAVIGATED:
            navigated = FrameNavigatedEvent.model_validate(frame).params.frame
            if navigated.parent_id is None:
                # The page left behind never reports its requests ended; the new document's own stays.
                self._requests &= {navigated.loader_id}

    def _in_use(self) -> bool:
        return self._viewers > 0 or self._mux.owes_reply or self._now() < self._cell_until

    def _quiet_in(self) -> float:
        """Seconds until the session counts as quiet: 0 or less when it already does."""
        if self._in_use():
            return BROWSER_SLEEP_IN_USE_CHECK_SECONDS
        quiet_at = self._last_acted + BROWSER_SLEEP_LOADING_SECONDS
        if not self._requests:
            settled_at = max(self._last_acted, self._last_loaded) + BROWSER_SLEEP_QUIET_SECONDS
            quiet_at = min(quiet_at, settled_at)
        return quiet_at - self._now()

    async def _until_quiet(self) -> None:
        while (left := self._quiet_in()) > 0:
            self._changed.clear()
            with suppress(TimeoutError):
                await asyncio.wait_for(self._changed.wait(), left)

    async def _processes(self) -> list[psutil.Process]:
        if self._known is None or self._now() >= self._known_until:
            self._known = []
            found = await self._find()
            # A frame that changed during the lookup reset this to None: ask again next time.
            if self._known is None:
                return found
            self._known = found
            self._known_until = self._now() + BROWSER_SLEEP_PROCESSES_SECONDS
        return self._known

    async def _run(self) -> None:
        while True:
            await self._until_quiet()
            uses = self._uses
            try:
                processes = await self._processes()
            except CdpConnectionClosed:
                return
            except (
                CdpCommandError,
                CDPTimeoutError,
                PageProcessUnknown,
                TimeoutError,
                psutil.Error,
            ) as exc:
                # The pages stay awake, which costs CPU and nothing else; the next use tries again.
                self._known = None
                log.warning(
                    f"{LogTag.BROWSER} browser session could not be put to sleep",
                    error_type=type(exc).__name__,
                )
            else:
                if self._uses != uses or self._in_use():
                    continue
                self._stop(processes)
            while self._uses == uses:
                self._changed.clear()
                await self._changed.wait()

    def _stop(self, processes: list[psutil.Process]) -> None:
        for process in processes:
            if _signalled(process.suspend):
                self._stopped.append(process)

    def _wake(self) -> None:
        stopped, self._stopped = self._stopped, []
        self._wakes += bool(stopped)
        for process in stopped:
            _signalled(process.resume)


def _signalled(send: Callable[[], None]) -> bool:
    """Send a stop or continue; False when the process has exited, which psutil also says of a reused pid."""
    try:
        send()
    except psutil.NoSuchProcess:
        return False
    return True
