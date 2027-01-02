"""A named browser waiting for a place to open, listed so GAIA can say it is queued."""

from __future__ import annotations

from pydantic import BaseModel

from app.constants.browser import BROWSER_QUEUED_PREFIX, BROWSER_QUEUED_SECONDS
from app.db.redis import redis_cache
from app.services.browser.store import chat_browser_keys, note_named


class QueuedBrowser(BaseModel):
    """What the chat calls a browser not open yet, and what it is for."""

    name: str | None
    task: str


def _key(browser: str) -> str:
    return f"{BROWSER_QUEUED_PREFIX}{browser}"


async def note_queued(browser: str, queued: QueuedBrowser) -> None:
    """List a browser as waiting its turn; it lapses by itself when nobody says so again."""
    await note_named(browser)
    await redis_cache.client.set(_key(browser), queued.model_dump_json(), ex=BROWSER_QUEUED_SECONDS)


async def leave_queue(browser: str) -> None:
    await redis_cache.client.delete(_key(browser))


async def chat_queued(conversation_id: str) -> list[QueuedBrowser]:
    """Return the conversation's browsers waiting their turn."""
    found = [
        await redis_cache.client.get(_key(key)) for key in await chat_browser_keys(conversation_id)
    ]
    return [QueuedBrowser.model_validate_json(raw) for raw in found if raw is not None]
