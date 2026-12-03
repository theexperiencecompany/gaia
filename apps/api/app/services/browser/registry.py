"""Who owns a live browser session, read by its session id.

Maps a host session_id to the user who owns it (for live-view authorization),
the conversation whose browser it is (for a handoff decision) and the host's
live-view WebSocket URL (so the proxy needs no round-trip). The entry is part
of the live browser's record (native/store.py): written, renewed and deleted
with it, so it lives exactly as long as the browser does.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.db.redis import redis_cache

_KEY_PREFIX = "browser:sess:"


class SessionRegistryEntry(BaseModel):
    """Who owns a browser session, whose conversation it serves and where the host streams its live view."""

    owner: str
    conversation_id: str
    live_ws: str | None


def registry_key(session_id: str) -> str:
    return f"{_KEY_PREFIX}{session_id}"


async def get_session_entry(session_id: str) -> SessionRegistryEntry | None:
    """Return the full registry entry (owner, conversation, live-view WS URL), or None if unknown."""
    return await redis_cache.get(registry_key(session_id), model=SessionRegistryEntry)


async def session_owner(session_id: str) -> str | None:
    """Return the user id that owns session_id, or None if it is not registered."""
    entry = await get_session_entry(session_id)
    return entry.owner if entry else None
