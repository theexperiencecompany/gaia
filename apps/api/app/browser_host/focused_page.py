"""The page the user sees, opened for one trusted host read or write outside the CDP gate."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from app.browser_host.cdp_mux import CdpFrame, cdp_attach, cdp_detach
from app.browser_host.host import BrowserHost, HostSession


def _discard(_frame: CdpFrame) -> None:
    """Swallow the events of a page session opened for one call."""


@asynccontextmanager
async def focused_page(
    host: BrowserHost, session: HostSession, *, timeout: float
) -> AsyncGenerator[str]:
    """Yield a CDP session on the focused page: the session's own, else one attached for this use."""
    target = await host.focused_target_id(session) or session.target_id
    if target == session.target_id:
        yield session.page_session
        return
    page_session = await cdp_attach(session.mux, target, _discard, timeout=timeout)
    try:
        yield page_session
    finally:
        await cdp_detach(session.mux, page_session, timeout=timeout)
