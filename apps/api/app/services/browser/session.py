"""Browser-host session lifecycle: create and release.

The infrastructure layer: it talks to gaia-browser-host through host_client
and knows nothing about who drives the browser. The user's saved login for the
start site is seeded when the session opens and saved back when it is released.
"""

from __future__ import annotations

from playwright.sync_api import StorageState
from pydantic import BaseModel, Field

from app.config.settings import settings
from app.constants.browser import (
    BROWSER_ENGINE_PROBE_TIMEOUT_SECONDS,
    BrowserEngine,
    EngineFailure,
)
from app.constants.log_tags import LogTag
from app.db.unit_of_work import unit_of_work
from app.services.browser import host_client
from app.services.browser.exceptions import (
    BrowserAutomationError,
    BrowserSessionGone,
    BrowserUnavailableError,
)
from app.services.browser.storage_persistence import (
    load_storage_state,
    refresh_storage_state,
    save_storage_state,
    storage_state_for_host,
)
from app.utils.sites import host_of
from shared.py.wide_events import log


def chrome_host_url() -> str:
    """Return the Chrome host every browser opens on: BROWSER_CHROME_HOST_URL, or BROWSER_HOST_URL when it runs Chrome itself."""
    return settings.BROWSER_CHROME_HOST_URL or settings.BROWSER_HOST_URL


class BrowserHostSession(BaseModel):
    """Client-side handle to one browser-host context (CDP + live endpoints)."""

    session_id: str
    cdp_url: str
    #: The browser host this context lives on: the primary engine's, or the
    #: fallback's after a switch.
    host_url: str
    #: The engine the host runs this context on, as the host reported it.
    engine: BrowserEngine
    #: Whether that engine is Fortress, which fingerprints itself, as the host reported it.
    fortress: bool
    #: Where the host streams this context's live view; None when it streams none.
    live_ws: str | None
    #: The site the session opened on, where a sign-in on an unknown page is saved.
    start_domain: str | None
    #: The sites the user said a sign-in finished on: their state is saved as a login.
    login_domains: set[str] = Field(default_factory=set)
    #: The site it was seeded with a saved login for: its state is written back over
    #: that login (a rotated token), and only while the user still keeps it.
    seeded_domains: set[str] = Field(default_factory=set)

    def mark_authenticated(self, url: str | None) -> None:
        """Record that the user said a sign-in finished here, on url's site, so the returned state is saved under it on release.

        The site signed in to, not the one the run started on: a run given no
        start URL once completed a login and saved nothing.
        """
        domain = self._site_of(url)
        if domain is not None:
            self.login_domains.add(domain)

    def forget_login(self, url: str | None) -> None:
        """Stop saving a login for url's site: the run is asking the user to sign in there, so none is held."""
        domain = self._site_of(url)
        if domain is not None:
            self.login_domains.discard(domain)
            self.seeded_domains.discard(domain)

    def _site_of(self, url: str | None) -> str | None:
        return host_of(url) or self.start_domain


async def engine_failure(session: BrowserHostSession) -> EngineFailure | None:
    """Ask the host whether the engine under session still serves it; None when it does.

    The host is the one witness a run can trust here: Browser-Use reports a
    crashed, dropped or wedged engine only as step failures it ends the run on.
    """
    try:
        info = await host_client.get_session(
            session.session_id, session.host_url, timeout=BROWSER_ENGINE_PROBE_TIMEOUT_SECONDS
        )
    except BrowserSessionGone:
        return EngineFailure.SESSION_GONE
    except BrowserUnavailableError:
        return EngineFailure.UNRESPONSIVE
    return None if info.live else EngineFailure.SESSION_GONE


async def open_host_session(
    *,
    user_id: str,
    host_url: str,
    start_url: str | None = None,
) -> BrowserHostSession:
    """Create a host session seeded with start_url's saved login.

    Raises BrowserUnavailableError, or BrowserConcurrencyLimit at capacity.
    """
    domain = host_of(start_url)
    saved_login = await load_storage_state(user_id, domain)
    seeded_domains = {domain} if saved_login is not None and domain is not None else set()
    host = await host_client.create_session(saved_login, host_url)
    session = BrowserHostSession(
        session_id=host.session_id,
        cdp_url=host.cdp_ws,
        host_url=host_url,
        engine=host.engine,
        fortress=host.fortress,
        live_ws=host.live_ws,
        start_domain=domain,
        seeded_domains=seeded_domains,
    )
    log.set(browser={"session_id": session.session_id, "operation": "create"})
    log.info(f"{LogTag.BROWSER} Browser session created")
    return session


async def _save_logins(session: BrowserHostSession, user_id: str, state: StorageState) -> None:
    """Save each of the session's login and seeded domains its own slice of state."""
    # Saving every run turned the login store into an invisible preference
    # cache: one task's Deutsch cookie answered the next task in German.
    async with unit_of_work():
        for login_domain in session.login_domains:
            await save_storage_state(
                user_id, login_domain, storage_state_for_host(state, login_domain)
            )
        for seeded in session.seeded_domains - session.login_domains:
            await refresh_storage_state(user_id, seeded, storage_state_for_host(state, seeded))


async def save_open_logins(session: BrowserHostSession, user_id: str) -> None:
    """Save the open session's login_domains from its state now: a sign-in the user just finished, kept before the browser closes.

    A failed read is logged and left to the save on release, which reads it again.
    """
    if not session.login_domains:
        return
    try:
        state = await host_client.read_storage_state(session.session_id, session.host_url)
    except BrowserAutomationError as exc:
        log.warning(
            f"{LogTag.BROWSER} Signed-in state unread; it is saved when the browser closes",
            error_type=type(exc).__name__,
            browser={"session_id": session.session_id, "operation": "save_open_logins"},
        )
        return
    await _save_logins(session, user_id, state)


async def release_host_session(session: BrowserHostSession, user_id: str) -> None:
    """Dispose the host session and save each of its login_domains its own slice of the returned state; never raises."""
    try:
        returned_state = await host_client.delete_session(session.session_id, session.host_url)
        await _save_logins(session, user_id, returned_state)
        log.info(f"{LogTag.BROWSER} Browser session released")
    except Exception as exc:
        log.warning(
            f"{LogTag.BROWSER} Failed to release browser session",
            error_type=type(exc).__name__,
            browser={"session_id": session.session_id, "operation": "release_failed"},
        )
