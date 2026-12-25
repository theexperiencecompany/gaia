"""What a live view tells its viewer besides pictures: pointers, the page's questions, and what it can press.

Questions and controls are only the user's to answer while they hold the browser, so
they are sent, and taken back, as it changes hands.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

from app.browser_host.cdp_mux import CdpCommandError, CDPTimeoutError
from app.browser_host.live_stream import Stream, Viewer
from app.browser_host.native_controls import read_native_controls
from app.browser_host.pointer_shape import read_pointer_shape
from app.browser_host.pumps import first_set
from app.browser_host.typing_fields import TypingField, read_typing_fields
from app.constants.log_tags import LogTag
from app.utils.sites import host_of
from shared.py.wide_events import log

if TYPE_CHECKING:
    from fastapi import WebSocket

    from app.browser_host.host import HostSession

# The least time between two reads of what the page lets the user type into and press.
_PLACES_READ_INTERVAL_SECONDS = 0.2
# And between two reads of the shape the mouse takes there.
_SHAPE_READ_INTERVAL_SECONDS = 0.1


async def send_pointer(client_ws: WebSocket, session: HostSession, viewer: Viewer) -> None:
    """Send each move of the agent's pointer after the last one delivered, so a late viewer is not shown a stale one."""
    while True:
        # Taken before the read, so a move between the read and the wait still wakes this.
        moved = session.pointer_moved
        pointer = session.pointer
        if pointer is not None and pointer is not viewer.pointer:
            clicks_before = viewer.pointer.clicks if viewer.pointer else 0
            await client_ws.send_text(
                json.dumps(
                    {
                        "type": "cursor",
                        "x": pointer.x,
                        "y": pointer.y,
                        "clicks": pointer.clicks,
                        "pressed": pointer.clicks > clicks_before,
                    }
                )
            )
            viewer.pointer = pointer
        await moved.wait()


async def send_shape(
    client_ws: WebSocket, session: HostSession, stream: Stream, viewer: Viewer
) -> None:
    """Send a mouse the shape it takes over the page, each time that changes."""
    while True:
        await stream.under_mouse.wait()
        stream.under_mouse.clear()
        if viewer.mouse is None:
            continue
        try:
            shape = await read_pointer_shape(session.mux, stream.page_session, *viewer.mouse)
        except (CDPTimeoutError, CdpCommandError) as exc:
            # The page is between documents; its next frame rereads it.
            log.warning(
                f"{LogTag.BROWSER} Could not read the pointer's shape on the live page",
                error_type=type(exc).__name__,
            )
            continue
        if shape != viewer.shape:
            viewer.shape = shape
            await client_ws.send_text(json.dumps({"type": "pointer", "shape": shape}))
        await asyncio.sleep(_SHAPE_READ_INTERVAL_SECONDS)


async def send_questions(
    client_ws: WebSocket, session: HostSession, target_id: str, viewer: Viewer
) -> None:
    """Show the user the question the page waits on, and take it down once it no longer does."""
    while True:
        changed, changed_hands = session.questions.changed, session.fit.changed_hands
        asked = session.questions.on(target_id) if session.fit.user_holds else None
        if asked is not viewer.asked:
            viewer.asked = asked
            question = None
            if asked is not None:
                question = {
                    "number": asked.number,
                    "kind": asked.dialog.type,
                    "message": asked.dialog.message,
                    "answer": asked.dialog.default_prompt,
                    "site": host_of(asked.dialog.url),
                }
            await client_ws.send_text(json.dumps({"type": "question", "question": question}))
        await first_set(changed, changed_hands)


async def send_places(
    client_ws: WebSocket, session: HostSession, stream: Stream, viewer: Viewer
) -> None:
    """Send where the page can be typed into (a phone or tablet) and pressed, each time that changes."""
    # pragma: no mutate start — any start that is no list of fields differs from the first read
    sent: list[TypingField] | None = None
    # pragma: no mutate end
    changed_hands = session.fit.changed_hands
    while True:
        await first_set(stream.painted, changed_hands)
        stream.painted.clear()
        # Taken before the read, so a change of hands during it, or the pause after, still wakes this.
        changed_hands = session.fit.changed_hands
        if viewer.viewport is None and not session.fit.user_holds and not viewer.controls:
            continue
        try:
            if viewer.viewport is not None:
                fields = await read_typing_fields(session.mux, stream.page_session)
                if fields != sent:
                    sent = fields
                    await client_ws.send_text(
                        json.dumps({"type": "fields", "fields": [f.model_dump() for f in fields]})
                    )
            await _send_controls(client_ws, session, stream, viewer)
        except (CDPTimeoutError, CdpCommandError) as exc:
            # The page is between documents; its next frame rereads it.
            log.warning(
                f"{LogTag.BROWSER} Could not read what the live page takes",
                error_type=type(exc).__name__,
            )
            continue
        await asyncio.sleep(_PLACES_READ_INTERVAL_SECONDS)


async def _send_controls(
    client_ws: WebSocket, session: HostSession, stream: Stream, viewer: Viewer
) -> None:
    controls = (
        await read_native_controls(session.mux, stream.target_id, stream.page_session)
        if session.fit.user_holds
        else []
    )
    if controls != viewer.controls:
        viewer.controls = controls
        await client_ws.send_text(
            json.dumps({"type": "controls", "controls": [c.model_dump() for c in controls]})
        )
