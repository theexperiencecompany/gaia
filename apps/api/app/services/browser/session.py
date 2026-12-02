"""Browser-host session lifecycle: create, live-view URL, guaranteed release.

The infrastructure layer: it talks to gaia-browser-host through host_client
and knows nothing about the agent. The session is always released on exit
(success, error or cancellation) so no browser context is orphaned; the user's
saved login for the target domain is seeded before the agent gets the session
and persisted back when it ends.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from playwright.sync_api import StorageState

from app.config.settings import settings
from app.constants.browser import (
    BROWSER_ENGINE_PROBE_TIMEOUT_SECONDS,
    BROWSER_SESSION_LEASE_RENEW_SECONDS,
    BrowserEngine,
    EngineFailure,
)
from app.constants.log_tags import LogTag
from app.services.browser import host_client
from app.services.browser.exceptions import BrowserSessionGone, BrowserUnavailableError
from app.services.browser.registry import register_session, unregister_session
from app.services.browser.storage_persistence import (
    load_storage_state,
    overlay_storage_state,
    save_storage_state,
    storage_state_for_host,
)
from app.utils.background_tasks import spawn_background_task
from app.utils.sites import host_of
from shared.py.wide_events import log


def hosts_for(engine: BrowserEngine) -> tuple[str, str | None]:
    """Return the host a run that wants engine opens on, and the Chrome host behind it.

    BROWSER_FALLBACK_HOST_URL, when set, is a Chrome host. BROWSER_HOST_URL is the
    primary, whichever engine it runs; its sessions report that engine. Chrome is
    the default engine, Obscura an opt-in one.
    """
    chrome_host = settings.BROWSER_FALLBACK_HOST_URL
    if engine is BrowserEngine.OBSCURA:
        return settings.BROWSER_HOST_URL, chrome_host
    return chrome_host or settings.BROWSER_HOST_URL, None


@dataclass(slots=True)
class BrowserHostSession:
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
    #: The site the session opened on, where a sign-in on an unknown page is saved.
    start_domain: str | None = None
    #: The sites its returned state is saved under as a login on release: one it
    #: was seeded with a saved login for, or one the user said a sign-in finished on.
    login_domains: set[str] = field(default_factory=set)
    #: Set once the host no longer holds the session: nothing can be done in it after.
    gone: asyncio.Event = field(default_factory=asyncio.Event, repr=False, compare=False)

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

    def _site_of(self, url: str | None) -> str | None:
        return host_of(url) or self.start_domain


@dataclass(frozen=True, slots=True)
class LiveSessionState:
    """A live session's cookies and localStorage, and the session they were read from.

    What a run takes with it to another engine, so it opens there as the same
    signed-in browser. The session opened with it takes over the source's
    logins, so the source, released after the handover, never saves one.
    """

    storage_state: StorageState
    source: BrowserHostSession


async def hand_over_state(session: BrowserHostSession) -> LiveSessionState:
    """Read session's live state for the session taking its run over; raises BrowserUnavailableError when its engine cannot give it."""
    storage_state = await host_client.get_storage_state(session.session_id, session.host_url)
    return LiveSessionState(storage_state=storage_state, source=session)


async def keep_session_alive(session: BrowserHostSession) -> None:
    """Renew the host's lease on session for as long as this runs, or until the host has lost it.

    The host disposes a session whose lease runs out, which is how a dead
    worker's browser is reclaimed; a failed renewal is logged and the next one,
    well inside the lease, tries again. A session the host no longer holds is
    marked gone. Run under spawn_background_task, cancel to let go.
    """
    while True:
        await asyncio.sleep(BROWSER_SESSION_LEASE_RENEW_SECONDS)
        try:
            await host_client.renew_session_lease(session.session_id, session.host_url)
        except BrowserSessionGone:
            log.warning(
                f"{LogTag.BROWSER} Browser session gone from its host",
                browser={"session_id": session.session_id, "operation": "lease_renewal"},
            )
            session.gone.set()
            return
        except BrowserUnavailableError as exc:
            log.warning(
                f"{LogTag.BROWSER} Browser session lease renewal failed",
                error_type=type(exc).__name__,
                browser={"session_id": session.session_id, "operation": "lease_renewal"},
            )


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
    carried: LiveSessionState | None = None,
) -> BrowserHostSession:
    """Create a host session seeded with start_url's saved login (under carried's state), and register it for its live view.

    Raises BrowserUnavailableError, or BrowserConcurrencyLimit at capacity; a
    session that could not be registered is released before raising.
    """
    domain = host_of(start_url)
    saved_login = await load_storage_state(user_id, domain)
    # A seeded run writes its state back so a rotated token is not lost.
    login_domains = {domain} if saved_login is not None and domain is not None else set()
    storage_state = saved_login
    if carried is not None:
        source = carried.source
        # The sites the source opened on or held a login for: a logout there can leave no cookie behind to show it.
        held = {site for site in (source.start_domain, *source.login_domains) if site}
        storage_state = overlay_storage_state(saved_login, carried.storage_state, held)

    host = await host_client.create_session(storage_state, host_url)
    if carried is not None:
        # This session holds the source's logins from here on: a sign-in the run is
        # asked to repeat is forgotten here, and the source saves none on release.
        login_domains |= carried.source.login_domains
        carried.source.login_domains.clear()
    session = BrowserHostSession(
        session_id=host.session_id,
        cdp_url=host.cdp_ws,
        host_url=host_url,
        engine=host.engine,
        fortress=host.fortress,
        start_domain=domain,
        login_domains=login_domains,
    )
    log.set(browser={"session_id": session.session_id, "operation": "create"})
    log.info(f"{LogTag.BROWSER} Browser session created")
    if not await register_session(session.session_id, user_id, live_ws=host.live_ws):
        # Without the ownership entry the live-view link we hand the user can
        # never authorize; fail the session instead of stranding them in a
        # handoff they can't open.
        await release_host_session(session, user_id)
        raise BrowserUnavailableError(
            "Could not register the browser session (storage unavailable)."  # pragma: no mutate
        )
    return session


async def release_host_session(session: BrowserHostSession, user_id: str) -> None:
    """Dispose the host session and save each of its login_domains its own slice of the returned state; never raises."""
    try:
        returned_state = await host_client.delete_session(session.session_id, session.host_url)
        # Saving every run turned the login store into an invisible preference
        # cache: one task's Deutsch cookie answered the next task in German.
        for login_domain in session.login_domains:
            await save_storage_state(
                user_id, login_domain, storage_state_for_host(returned_state, login_domain)
            )
        log.info(f"{LogTag.BROWSER} Browser session released")
    except Exception as exc:
        log.warning(
            f"{LogTag.BROWSER} Failed to release browser session",
            error_type=type(exc).__name__,
            browser={"session_id": session.session_id, "operation": "release_failed"},
        )
    await unregister_session(session.session_id)


@asynccontextmanager
async def browser_session(
    *,
    user_id: str,
    host_url: str,
    start_url: str | None = None,
    carried: LiveSessionState | None = None,
) -> AsyncIterator[BrowserHostSession]:
    """Create a browser-host session (open_host_session), yield it with its lease held, and always release it."""
    session = await open_host_session(
        user_id=user_id, host_url=host_url, start_url=start_url, carried=carried
    )
    # The job holds the session's lease for its whole life, paused or not.
    lease = spawn_background_task(keep_session_alive(session))
    try:
        yield session
    finally:
        lease.cancel()
        await release_host_session(session, user_id)
