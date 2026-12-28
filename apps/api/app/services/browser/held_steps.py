"""Judges the steps the browser host holds: page JavaScript a cell asks about, and what a press sends.

The host holds a request a press caused until GAIA says whether it commits anything. One
watcher per live browser (live.py starts it) judges each as it is held, for as long as the
browser lives: a page may send well after the cell that pressed has ended.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import hashlib
from typing import TYPE_CHECKING

from app.browser_host.sandbox_wire import CheckAnswer, RefusalKind
from app.browser_host.wire import RefusalInfo
from app.constants.browser import (
    BROWSER_HARMLESS_KEPT,
    BROWSER_SENDS_RETRY_SECONDS,
    IrreversibleKind,
)
from app.constants.log_tags import LogTag
from app.services.browser import host_client
from app.services.browser.exceptions import (
    BrowserHostConflict,
    BrowserSessionGone,
    BrowserUnavailableError,
)
from app.services.browser.page_check import check_held_step
from app.utils.sites import host_of
from shared.py.wide_events import log

if TYPE_CHECKING:
    from app.services.browser.live import LiveBrowser


def _harmless_key(refusal: RefusalInfo) -> str:
    """Name a held step by the judge's whole input: a script by its site, a press by its very page."""
    where = refusal.url if refusal.control else host_of(refusal.url)
    held = f"{where}\n{refusal.summary}\n{refusal.code}{refusal.control}"
    return hashlib.sha256(held.encode()).hexdigest()


async def judge_held(browser: LiveBrowser, refusal_id: str) -> CheckAnswer:
    """Judge a held step: permit a harmless one on the host, hold a final one for approval."""
    host = browser.host
    refusal = await host_client.read_refusal(host, refusal_id)
    if refusal.kind is not RefusalKind.NEEDS_CHECK:
        # The judge only weighs what the gate held for it: a plainly final step waits for the user.
        return {"permitted": False}
    seen = _harmless_key(refusal)
    if seen in browser.record.harmless:
        log.set_ns("browser", page_check={"final": None, "cached": True})
        await host_client.permit_refusal(host, refusal_id)
        return {"permitted": True}
    verdict = await check_held_step(browser.owner.user_id, refusal)
    log.set_ns(
        "browser",
        page_check={"final": verdict.final.value if verdict.final else None, "cached": False},
    )
    if verdict.final is None:
        browser.record.harmless = [*browser.record.harmless, seen][-BROWSER_HARMLESS_KEPT:]
        await host_client.permit_refusal(host, refusal_id)
        return {"permitted": True}
    summary = browser.secrets.mask(verdict.summary)
    await host_client.judge_refusal(host, refusal_id, verdict.final, summary)
    return {"permitted": False}


async def _judge_send(browser: LiveBrowser, refusal_id: str) -> None:
    """Judge one held request; when no judge can say, it is a final step: the user decides."""
    host = browser.host
    try:
        await judge_held(browser, refusal_id)
    except Exception as exc:
        log.warning(
            f"{LogTag.BROWSER} a held request could not be judged; the user is asked",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        # Unreached or already let go of, the request is never released: the host drops what no one permits.
        with suppress(BrowserHostConflict, BrowserUnavailableError):
            refusal = await host_client.read_refusal(host, refusal_id)
            await host_client.judge_refusal(
                host, refusal_id, IrreversibleKind.SUBMIT, refusal.summary
            )


async def judge_sends(browser: LiveBrowser) -> None:
    """Judge each request the browser's presses cause as the host holds it, until the host lets the browser go."""
    place = 0
    async with asyncio.TaskGroup() as judging:
        while True:
            try:
                held = await host_client.next_sends(browser.host, place)
            except BrowserSessionGone:
                return
            except BrowserUnavailableError:
                # What waits stays held on the host until this watcher reaches it again.
                await asyncio.sleep(BROWSER_SENDS_RETRY_SECONDS)
                continue
            if not held.holds:
                return
            place = held.place
            for refusal_id in held.refusal_ids:
                judging.create_task(_judge_send(browser, refusal_id))
