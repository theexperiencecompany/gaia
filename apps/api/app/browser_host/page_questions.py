"""The dialogs a session's pages open (alert, confirm, prompt, leave page), for the user to answer.

A page with one open answers nothing else, and Chrome takes an answer only from a
connection that watched the page before it opened. So the host keeps one page session of
its own on every page a user is shown: a viewer that comes back mid-question is asked again.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import itertools

from app.browser_host.cdp_mux import (
    CdpCommandError,
    CdpFrame,
    CdpMux,
    cdp_attach,
    cdp_call,
)
from app.browser_host.cdp_policy import DIALOG_CLOSED, DIALOG_OPENING
from app.browser_host.cdp_shapes import DialogOpeningEvent, EventHead, OpenDialog
from app.browser_host.sandbox_wire import DIALOG_METHOD
from app.constants.browser import BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS

_DETACHED_EVENT = "Target.detachedFromTarget"


@dataclass(frozen=True, slots=True, eq=False)
class PageQuestion:
    """One open dialog; its number keeps a late answer from landing on the next one."""

    number: int
    dialog: OpenDialog


class PageQuestions:
    """The open dialog of each page the host watches, and the sessions it watches them on."""

    def __init__(self, mux: CdpMux) -> None:
        self._mux = mux
        self._watching: dict[str, str] = {}
        self._open: dict[str, PageQuestion] = {}
        self._numbers = itertools.count(1)
        #: Set (and replaced) whenever a question opens or closes.
        self.changed = asyncio.Event()

    async def watch(self, target_id: str, also: Callable[[CdpFrame], None] | None = None) -> str:
        """Return the host's own session on a page, attaching it the first time; also hears its events too."""
        watching = self._watching.get(target_id)
        if watching is not None:
            return watching
        page_session = await cdp_attach(
            self._mux,
            target_id,
            self._listener(target_id, also),
            timeout=BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS,
        )
        self._watching[target_id] = page_session
        # Chromium reports dialogs, and runs a session's init scripts, only once Page is enabled on it.
        await cdp_call(self._mux, "Page.enable", session_id=page_session)
        return page_session

    def on(self, target_id: str) -> PageQuestion | None:
        """Return the question a page waits on, if any."""
        return self._open.get(target_id)

    async def until_asked(self, target_id: str) -> None:
        """Return once the page waits on a question."""
        while target_id not in self._open:
            await self.changed.wait()

    async def until_answered(self, target_id: str) -> None:
        """Return once the page waits on no question."""
        while target_id in self._open:
            await self.changed.wait()

    async def answer(self, target_id: str, number: int, *, accept: bool, text: str) -> None:
        """Answer a page's question; one already closed, or not the one meant, is left alone."""
        question = self._open.get(target_id)
        if question is None or question.number != number:
            return
        try:
            await cdp_call(
                self._mux,
                DIALOG_METHOD,
                {"accept": accept, "promptText": text},
                session_id=self._watching[target_id],
            )
        except CdpCommandError:
            # The page closed it first; its own event says so too, unless the page went with it.
            self._closed(target_id)

    async def dismiss(self) -> None:
        """Answer every open question no, as nobody is left to."""
        for target_id, question in list(self._open.items()):
            await self.answer(target_id, question.number, accept=False, text="")
            await self.until_answered(target_id)

    def _listener(
        self, target_id: str, also: Callable[[CdpFrame], None] | None
    ) -> Callable[[CdpFrame], None]:
        def hear(frame: CdpFrame) -> None:
            if also is not None:
                also(frame)
            method = EventHead.model_validate(frame).method
            if method == DIALOG_OPENING:
                dialog = DialogOpeningEvent.model_validate(frame).params
                self._open[target_id] = PageQuestion(next(self._numbers), dialog)
                self._announce()
            elif method == DIALOG_CLOSED:
                self._closed(target_id)
            elif method == _DETACHED_EVENT:
                self._watching.pop(target_id, None)
                self._closed(target_id)

        return hear

    def _closed(self, target_id: str) -> None:
        if self._open.pop(target_id, None) is not None:
            self._announce()

    def _announce(self) -> None:
        changed, self.changed = self.changed, asyncio.Event()
        changed.set()
