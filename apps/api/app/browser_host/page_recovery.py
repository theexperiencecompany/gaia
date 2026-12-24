"""Brings a crashed page back, so the agent finds it again instead of a tab that never answers.

Chromium keeps a crashed tab, its CDP sessions and their init scripts, and answers nothing
until the tab navigates. Its address is opened afresh: a reload would send a submitted
form a second time.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from app.browser_host.cdp_mux import CdpFrame, CdpMux, cdp_attach, cdp_call, cdp_detach
from app.browser_host.cdp_shapes import CrashedEvent, EventHead
from app.constants.browser import BROWSER_CRASH_LOOP_SECONDS, BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS

_TARGET_CRASHED = "Target.targetCrashed"
_BLANK_PAGE = "about:blank"


def crash_sink(crashed: Callable[[str], None]) -> Callable[[CdpFrame], None]:
    """Return a sink for an engine's root connection that names each target that crashes."""

    def sink(frame: CdpFrame) -> None:
        if EventHead.model_validate(frame).method == _TARGET_CRASHED:
            crashed(CrashedEvent.model_validate(frame).params.target_id)

    return sink


class PageRecovery:
    """Reopens one session's crashed pages, and blanks one that crashes again at once."""

    def __init__(self, mux: CdpMux) -> None:
        self._mux = mux
        self._now = asyncio.get_running_loop().time
        self._crashed_at: dict[str, float] = {}

    async def reopen(self, target_id: str, url: str) -> bool:
        """Open url again in the crashed page; False when it crashed again too soon and is blank instead."""
        now = self._now()
        last = self._crashed_at.get(target_id)
        self._crashed_at[target_id] = now
        reopened = last is None or now - last > BROWSER_CRASH_LOOP_SECONDS
        session = await cdp_attach(
            self._mux, target_id, _discard, timeout=BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS
        )
        try:
            await cdp_call(
                self._mux,
                "Page.navigate",
                {"url": url if reopened else _BLANK_PAGE},
                session_id=session,
            )
        finally:
            await cdp_detach(self._mux, session, timeout=BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS)
        return reopened


def _discard(_frame: CdpFrame) -> None:
    """Swallow the events of the session opened for one navigation."""
