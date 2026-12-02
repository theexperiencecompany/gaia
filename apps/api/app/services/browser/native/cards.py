"""What the user sees of a live browser: the same browser_task_data cards a Browser-Use job shows.

Each card goes out on the executor run's own stream, so the web chat and the
bots render it exactly as they render a job's. A step's photo is taken the
moment its action ends (one capture, scaled to BROWSER_NATIVE_SHOT_WIDTH, JPEG)
and published in the background: the loop never waits on an upload, and a
browser's cards stay in order because each publish waits on the one before it.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from hashlib import sha256

from app.constants.browser import BROWSER_TASK_EVENT, BrowserSessionStatus
from app.constants.log_tags import LogTag
from app.models.agent_models import current_stream_writer
from app.models.tool_card_registry import tool_card_data
from app.schemas.browser import (
    BrowserAction,
    BrowserCardSnapshot,
    BrowserHandoffSnapshot,
    BrowserResultSnapshot,
    BrowserSessionSnapshot,
    BrowserStepSnapshot,
)
from app.services.browser.native.live import NativeBrowser
from app.services.browser.replay import create_replay_link
from app.services.browser.screenshots import publish_step_screenshot
from app.utils.background_tasks import spawn_background_task
from shared.py.conversation_wire import ToolDataEntry
from shared.py.wide_events import log

#: Each browser's last pending card publish, which the next one waits on.
_PENDING: dict[str, asyncio.Task[None]] = {}


def _show(card: BrowserCardSnapshot) -> None:
    entry = ToolDataEntry(
        tool_name=BROWSER_TASK_EVENT,
        data=tool_card_data(BROWSER_TASK_EVENT, card),
        timestamp=datetime.now(UTC).isoformat(),
    )
    current_stream_writer()({"tool_data": entry})


def show_handoff(browser: NativeBrowser, card: BrowserHandoffSnapshot) -> None:
    """Show a handoff as it stands: waiting on the user, or how it ended."""
    _show(card.model_copy(update={"reason": browser.secrets.redact(card.reason)}))


def show_session(browser: NativeBrowser, task: str) -> None:
    """Show that a browser opened for task."""
    _show(
        BrowserSessionSnapshot(
            task=browser.secrets.redact(task),
            status=BrowserSessionStatus.RUNNING,
            session_id=browser.host.session_id,
        )
    )


async def photograph(browser: NativeBrowser) -> bytes | None:
    """Capture the visible page for a step card; None when the page does not answer."""
    try:
        return await browser.driver.photograph()
    except (RuntimeError, TimeoutError, ValueError, KeyError) as exc:
        # A page navigating away answers no capture; the step goes out without its photo.
        log.warning(f"{LogTag.BROWSER} Step photo not taken", error_type=type(exc).__name__)
        return None


def show_step(
    browser: NativeBrowser,
    *,
    caption: str,
    actions: list[BrowserAction],
    url: str | None,
    title: str | None,
    photo: bytes | None,
) -> None:
    """Show one step, its photo published in the background after the browser's earlier cards."""
    index = browser.next_step()
    previous = _PENDING.get(browser.host.session_id)
    writer = current_stream_writer()
    card = BrowserStepSnapshot(
        index=index,
        goal=browser.secrets.redact(caption),
        actions=[
            action.model_copy(
                update={
                    "inputs": {
                        key: browser.secrets.redact(value) if isinstance(value, str) else value
                        for key, value in action.inputs.items()
                    }
                }
            )
            for action in actions
        ],
        url=browser.secrets.redact(url) if url else url,
        title=title,
        frame_digest=sha256(photo).hexdigest() if photo else None,
    )

    async def publish() -> None:
        if previous is not None:
            await asyncio.wait([previous])
        shot = (
            await publish_step_screenshot(photo, browser.host.session_id, index) if photo else None
        )
        if shot is not None:
            browser.record.shots.append(shot)
        entry = ToolDataEntry(
            tool_name=BROWSER_TASK_EVENT,
            data=tool_card_data(BROWSER_TASK_EVENT, card.model_copy(update={"screenshot": shot})),
            timestamp=datetime.now(UTC).isoformat(),
        )
        writer({"tool_data": entry})

    _PENDING[browser.host.session_id] = spawn_background_task(publish(), name="native_step_card")


async def flush(browser: NativeBrowser) -> None:
    """Wait until every card the browser has shown so far is out."""
    pending = _PENDING.pop(browser.host.session_id, None)
    if pending is not None:
        await asyncio.wait([pending])


async def show_result(browser: NativeBrowser, summary: str) -> None:
    """Show the browser's closing card, with the recap of every step photo it published."""
    await flush(browser)
    _show(
        BrowserResultSnapshot(
            status=BrowserSessionStatus.COMPLETED,
            success=True,
            summary=browser.secrets.redact(summary),
            steps=browser.record.steps,
            replay_url=await create_replay_link(browser.host.session_id, browser.record.shots),
        )
    )
