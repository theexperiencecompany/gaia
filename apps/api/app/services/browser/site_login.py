"""A sign-in the user finished on their own phone, carried into the browser that waits on it.

The phone app opens the real site, the user signs in there, and the app sends what that
site stored: never the password. Only the waiting hand-off's own sites are taken, so a
request can plant nothing for any other. The hand-off then settles as a Done does.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from playwright.sync_api import StorageState

from app.browser_host.wire import SeedLoginRequest
from app.constants.browser import HandoffDecision, HandoffStatus, SensitiveCategory
from app.schemas.browser import SiteLoginRequest
from app.services.browser import host_client
from app.services.browser.exceptions import (
    BrowserClosedLoginKept,
    BrowserHandoffNotOwned,
    BrowserHostConflict,
    BrowserSessionGone,
    SiteLoginRefused,
)
from app.services.browser.handoff_buttons import decide_handoff_by_button
from app.services.browser.live import update_record
from app.services.browser.registry import get_handoff_entry
from app.services.browser.storage_persistence import save_storage_state, storage_state_for_host
from app.services.browser.store import BrowserRecord, load_record
from app.utils.sites import host_of, on_site, registrable_domain, site_of
from shared.py.wide_events import log

_SECURE_SCHEME = "https"


def _site(url: str | None) -> str | None:
    host = host_of(url)
    return registrable_domain(host) if host is not None else None


def sign_in_page(handed_over_on: str, start_url: str | None) -> str:
    """Return the page to sign in on from a fresh browser.

    A separate sign-in host (auth.openai.com) holds state of the browser that was sent
    there, so a phone starts where the task did and is sent to its own.
    """
    if start_url is not None and site_of(start_url) != site_of(handed_over_on):
        return start_url
    return handed_over_on


def _login_for(sites: set[str], login: SiteLoginRequest) -> StorageState | None:
    """Return the part of login that belongs to sites, their subdomains included; None when that holds no cookie."""

    def belongs(host: str | None) -> bool:
        return host is not None and any(on_site(host.lower(), site) for site in sites)

    cookies = [c.model_dump(by_alias=True) for c in login.cookies if belongs(c.domain)]
    origins = [o.model_dump(by_alias=True) for o in login.origins if belongs(host_of(o.origin))]
    log.set_ns("browser", login_cookies=len(cookies), login_origins=len(origins))
    return {"cookies": cookies, "origins": origins} if cookies else None


async def finish_sign_in(
    handoff_id: str, user_id: str, made: SiteLoginRequest
) -> HandoffStatus | None:
    """Sign the waiting browser in with a login made on the user's phone, and settle its hand-off as done.

    Returns None when no browser waits on that hand-off any more; raises
    BrowserHandoffNotOwned for another user's, SiteLoginRefused when the login is not for it, and
    BrowserClosedLoginKept when the browser had gone, with the login saved for the next one.
    """
    entry = await get_handoff_entry(handoff_id)
    if entry is None:
        return None
    if entry.owner != user_id:
        raise BrowserHandoffNotOwned("Not authorized to resolve this handoff")
    record = await load_record(entry.conversation_id)
    if record is None or record.handoff is None or record.handoff.handoff_id != handoff_id:
        return None
    if record.handoff.category is not SensitiveCategory.CREDENTIALS:
        raise SiteLoginRefused("This step is not a sign-in")
    sites = {
        site for page in (record.handoff.url, record.start_url) if (site := _site(page)) is not None
    }
    if urlsplit(made.url).scheme != _SECURE_SCHEME or _site(made.url) not in sites:
        raise SiteLoginRefused("The sign-in did not finish on the site it was asked for")
    login = _login_for(sites, made)
    if login is None:
        raise SiteLoginRefused("The site kept no login on the phone")
    try:
        await host_client.seed_login(
            record.host, SeedLoginRequest(url=made.url, storage_state=login)
        )
    except BrowserSessionGone as exc:
        for host in {host_of(made.url), host_of(record.start_url)}:
            if host is not None:
                await save_storage_state(user_id, host, storage_state_for_host(login, host))
        raise BrowserClosedLoginKept(entry.conversation_id) from exc
    except BrowserHostConflict as exc:
        raise SiteLoginRefused("GAIA cannot open the page the sign-in finished on") from exc

    def signed_in(held: BrowserRecord) -> BrowserRecord:
        # The sign-in host is marked as the hand-off settles; the site itself holds the login too.
        held.host.mark_authenticated(made.url)
        return held

    await update_record(entry.conversation_id, signed_in)
    return await decide_handoff_by_button(
        handoff_id, HandoffDecision.CONTINUE, user_id, None, signed_in_on_phone=True
    )
