"""One conversation's live browser, kept across the executor's tool calls and runs.

The executor's browser tools share one host context per conversation. This
process keeps its Browser-Use session in memory; any other process reattaches
over the Redis record (store.py). A renewer holds the host lease while the
record lives: every tool call restarts the record's idle window, and a record
that lapses is released, its logins saved. A process that dies leaves the
context to the host's own lease, so an abandoned browser never outlives it by
more than BROWSER_SESSION_LEASE_SECONDS.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
import time

from app.constants.browser import BROWSER_SESSION_LEASE_RENEW_SECONDS
from app.constants.browser_native import BROWSER_NATIVE_AGENT_NAME
from app.constants.log_tags import LogTag
from app.models.chat_models import ConversationSource
from app.schemas.browser import BrowserTaskSecret
from app.services.browser import host_client
from app.services.browser.exceptions import BrowserSessionGone, BrowserUnavailableError
from app.services.browser.jev.gateway import JevDecider
from app.services.browser.jev.secrets import RunSecrets
from app.services.browser.ledger import ModelCall, RunLedger
from app.services.browser.metering import meter_call
from app.services.browser.native.driver import PageDriver
from app.services.browser.native.store import (
    NativeBrowserRecord,
    delete_record,
    load_record,
    save_record,
)
from app.services.browser.session import (
    BrowserHostSession,
    chrome_host_url,
    engine_failure,
    open_host_session,
    release_host_session,
)
from app.utils.background_tasks import spawn_background_task
from shared.py.wide_events import log


@dataclass(frozen=True)
class BrowserOwner:
    """Whose browser a tool call drives: the user, their conversation, and the run it is metered to."""

    user_id: str
    conversation_id: str
    root_request_id: str | None = None
    #: Where the conversation lives: a bot's handoff is answered from the user's bot chat.
    source: ConversationSource | None = None
    #: The executor run calling: a stop asked of it stops a Jev burst too.
    stream_id: str | None = None


@dataclass
class NativeBrowser:
    """A live browser in this process: its host context, Browser-Use session and what the run learned."""

    owner: BrowserOwner
    host: BrowserHostSession
    record: NativeBrowserRecord
    driver: PageDriver
    secrets: RunSecrets = field(default_factory=lambda: RunSecrets({}))
    ledger: RunLedger = field(default_factory=RunLedger)
    #: Serialises the tool calls on this browser: a parallel call never acts on another's page.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    #: Whether this process has taken a snapshot, so element numbers mean something here.
    snapshotted: bool = False
    #: Jev's decisions client, opened at the browser's first burst and closed with it.
    jev_client: JevDecider | None = None
    #: The newest step card still publishing; the next one waits on it, so cards stay in order.
    card_publish: asyncio.Task[None] | None = None
    #: What the browser opens lazily (Jev's decisions client) is closed with.
    scope: AsyncExitStack = field(default_factory=AsyncExitStack)

    def __post_init__(self) -> None:
        self.ledger.on_call = self._meter

    def _meter(self, call: ModelCall) -> None:
        meter_call(
            call,
            user_id=self.owner.user_id,
            root_request_id=self.owner.root_request_id,
            agent_name=BROWSER_NATIVE_AGENT_NAME,
        )

    def next_step(self) -> int:
        """Take the next step card's index."""
        self.record.steps += 1
        return self.record.steps

    async def touch(self) -> None:
        """Save what the browser has shown and restart its idle window."""
        self.record.login_domains = sorted(self.host.login_domains)
        await save_record(self.owner.conversation_id, self.record)


#: This process's live browsers, by conversation.
_LIVE: dict[str, NativeBrowser] = {}
#: One open at a time per conversation in this process.
_OPENING: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


def _host_session(record: NativeBrowserRecord) -> BrowserHostSession:
    return BrowserHostSession(
        session_id=record.session_id,
        cdp_url=record.cdp_url,
        host_url=record.host_url,
        engine=record.engine,
        fortress=record.fortress,
        start_domain=record.start_domain,
        login_domains=set(record.login_domains),
    )


async def _connect(
    owner: BrowserOwner, host: BrowserHostSession, record: NativeBrowserRecord
) -> NativeBrowser:
    """Attach to the host context and start holding its lease."""
    driver = await PageDriver.connect(
        cdp_url=host.cdp_url, user_id=owner.user_id, fortress=host.fortress, engine=host.engine
    )
    browser = NativeBrowser(owner=owner, host=host, record=record, driver=driver)
    _LIVE[owner.conversation_id] = browser
    spawn_background_task(_hold(browser), name="native_browser_lease")
    return browser


async def attached_browser(owner: BrowserOwner) -> NativeBrowser | None:
    """Return the conversation's live browser, reattaching to it from its record; None when none is open."""
    record = await load_record(owner.conversation_id)
    live = _LIVE.get(owner.conversation_id)
    if record is not None and record.user_id != owner.user_id:
        # A conversation belongs to one user: another's call reaching its browser is a bug, not a miss.
        raise BrowserUnavailableError("This conversation's browser belongs to another user.")
    if record is None:
        if live is not None:
            await _drop(live)
        return None
    if live is not None and live.record.session_id == record.session_id:
        live.owner = owner
        return live
    if live is not None:
        await _drop(live)
    host = _host_session(record)
    # The host is the one witness of whether the context outlived this process.
    if (failure := await engine_failure(host)) is not None:
        log.warning(
            f"{LogTag.BROWSER} Live browser gone from its host; its record is dropped",
            failure=failure.value,
            browser={"session_id": record.session_id, "operation": "native_reattach"},
        )
        await delete_record(owner.conversation_id)
        return None
    return await _connect(owner, host, record)


async def open_browser(
    owner: BrowserOwner,
    start_url: str,
    secrets: dict[str, BrowserTaskSecret],
    charge: Callable[[], Awaitable[None]],
) -> tuple[NativeBrowser, bool]:
    """Return the conversation's live browser, opening one seeded for start_url's site when none is; True when it was opened now.

    charge runs only before a new browser opens (the plan quota), and raises to refuse it.
    """
    # Two opens in one model turn would otherwise both find none and open two contexts.
    async with _OPENING[owner.conversation_id]:
        return await _open(owner, start_url, secrets, charge)


async def _open(
    owner: BrowserOwner,
    start_url: str,
    secrets: dict[str, BrowserTaskSecret],
    charge: Callable[[], Awaitable[None]],
) -> tuple[NativeBrowser, bool]:
    browser = await attached_browser(owner)
    created = browser is None
    if browser is None:
        await charge()
        host_url = chrome_host_url()
        host = await open_host_session(
            user_id=owner.user_id, host_url=host_url, start_url=start_url
        )
        record = NativeBrowserRecord(
            user_id=owner.user_id,
            session_id=host.session_id,
            cdp_url=host.cdp_url,
            host_url=host.host_url,
            engine=host.engine,
            fortress=host.fortress,
            start_domain=host.start_domain,
            login_domains=sorted(host.login_domains),
            opened_at=time.time(),
        )
        try:
            await save_record(owner.conversation_id, record)
            browser = await _connect(owner, host, record)
        except BaseException:
            await delete_record(owner.conversation_id)
            await release_host_session(host, owner.user_id)
            raise
    browser.secrets.add(secrets)
    return browser, created


async def close_browser(browser: NativeBrowser) -> None:
    """Release the browser now: its logins are saved and its record goes."""
    await delete_record(browser.owner.conversation_id)
    await _release(browser)


async def _hold(browser: NativeBrowser) -> None:
    """Renew the host lease while the browser's record lives; release it once the record lapses."""
    conversation_id = browser.owner.conversation_id
    while _LIVE.get(conversation_id) is browser:
        await asyncio.sleep(BROWSER_SESSION_LEASE_RENEW_SECONDS)
        record = await load_record(conversation_id)
        if record is None or record.session_id != browser.record.session_id:
            log.info(
                f"{LogTag.BROWSER} Live browser idle; releasing it",
                browser={"session_id": browser.host.session_id, "operation": "native_idle"},
            )
            await _release(browser)
            return
        try:
            await host_client.renew_session_lease(browser.host.session_id, browser.host.host_url)
        except BrowserSessionGone:
            log.warning(
                f"{LogTag.BROWSER} Live browser gone from its host",
                browser={"session_id": browser.host.session_id, "operation": "native_lease"},
            )
            await delete_record(conversation_id)
            await _drop(browser)
            return
        except BrowserUnavailableError as exc:
            # The next renewal, well inside the lease, tries again.
            log.warning(
                f"{LogTag.BROWSER} Live browser lease renewal failed",
                error_type=type(exc).__name__,
                browser={"session_id": browser.host.session_id, "operation": "native_lease"},
            )


async def _release(browser: NativeBrowser) -> None:
    try:
        await _drop(browser)
    finally:
        await release_host_session(browser.host, browser.owner.user_id)


async def _drop(browser: NativeBrowser) -> None:
    """Forget the browser in this process and close what it opened, leaving the host context as it is."""
    if _LIVE.get(browser.owner.conversation_id) is browser:
        del _LIVE[browser.owner.conversation_id]
    await browser.scope.aclose()
    await browser.driver.disconnect()
