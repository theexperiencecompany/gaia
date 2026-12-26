"""What a live view tells its viewer besides the page itself: GAIA's pointer, and the page's questions.

Questions are only the user's to answer while they hold the browser, so they are sent,
and taken back, as it changes hands.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from app.browser_host.live_stream import Viewer
from app.browser_host.pumps import first_set
from app.utils.sites import host_of

if TYPE_CHECKING:
    from fastapi import WebSocket

    from app.browser_host.host import HostSession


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
