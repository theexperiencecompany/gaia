"""What the user sees of a live browser while a tool call drives it: browser_task_data cards on the run's stream.

Each card goes out on the executor run's own stream, so the web chat and the
bots render it. A step's photo (the host's capture, scaled to BROWSER_SHOT_WIDTH,
JPEG) is taken and published in the background: the executor never waits on a
capture or an upload, and a browser's cards stay in order because each publish
waits on the one before it. The closing card is the
release's (ending.py), wherever it is shown.
"""

from __future__ import annotations

import asyncio
from hashlib import sha256

from app.constants.browser import BrowserSessionStatus
from app.constants.log_tags import LogTag
from app.schemas.browser import (
    BrowserCardSnapshot,
    BrowserHandoffSnapshot,
    BrowserSessionSnapshot,
    BrowserStepSnapshot,
    BrowserTaskFrame,
)
from app.services.browser import host_client
from app.services.browser.exceptions import BrowserAutomationError
from app.services.browser.live import LiveBrowser
from app.services.browser.screenshots import publish_step_screenshot
from app.services.browser.sinks import card_entry, stream_sink
from app.utils.background_tasks import IfCut, spawn_background_task
from shared.py.wide_events import log


async def _show(card: BrowserCardSnapshot, words: str) -> None:
    await stream_sink()(card_entry(card), words)


async def show_handoff(browser: LiveBrowser, card: BrowserHandoffSnapshot) -> None:
    """Show a handoff waiting on the user."""
    reason = browser.secrets.redact(card.reason)
    await _show(card.model_copy(update={"reason": reason}), reason)


async def show_session(browser: LiveBrowser, task: str) -> None:
    """Show the browser's session for task on the calling run's card, once per run: a card names the browser it drives."""
    run = browser.owner.stream_id
    if run in browser.runs_shown:
        return
    browser.runs_shown.add(run)
    redacted = browser.secrets.redact(task)
    await _show(
        BrowserSessionSnapshot(
            task=redacted,
            status=BrowserSessionStatus.RUNNING,
            session_id=browser.host.session_id,
            browser=browser.record.name,
        ),
        redacted,
    )


async def _photograph(browser: LiveBrowser) -> bytes | None:
    """Capture the visible page for a step card; None when the page does not answer."""
    try:
        return await host_client.screenshot(browser.host)
    except BrowserAutomationError as exc:
        # A page navigating away answers no capture; the step goes out without its photo.
        log.warning(f"{LogTag.BROWSER} Step photo not taken", error_type=type(exc).__name__)
        return None


def show_step(
    browser: LiveBrowser,
    *,
    caption: str,
    url: str | None,
    title: str | None,
) -> None:
    """Show one step, its photo taken and published in the background after the browser's earlier cards."""
    index = browser.next_step()
    previous = browser.card_publish
    show = stream_sink()
    card = BrowserStepSnapshot(
        session_id=browser.host.session_id,
        index=index,
        goal=browser.secrets.redact(caption),
        url=browser.secrets.redact(url) if url else url,
        title=title,
    )

    async def publish() -> None:
        photo = await _photograph(browser)
        if previous is not None:
            await asyncio.wait([previous])
        shot = (
            await publish_step_screenshot(photo, browser.host.session_id, index) if photo else None
        )
        if shot is not None:
            browser.record.frames.append(BrowserTaskFrame(url=shot, caption=card.goal))
        shown = card.model_copy(
            update={
                "screenshot": shot,
                "frame_digest": sha256(photo).hexdigest() if photo else None,
            }
        )
        await show(card_entry(shown), card.goal)

    browser.card_publish = spawn_background_task(
        publish(), name="browser_step_card", if_cut=IfCut.LOST
    )
