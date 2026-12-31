"""Who owns a live browser session, read by its session id or by the handoff waiting on it.

Maps a host session_id to the user who owns it (for live-view authorization),
the conversation whose browser it is (for a handoff decision) and the host's
live-view WebSocket URL (so the proxy needs no round-trip). The same entry is
kept under the id of the handoff the browser waits on, so a handoff's button
finds its conversation from an opaque id. Both are part of the live browser's
record (store.py): written, renewed and deleted with it, so they live
exactly as long as the browser (and its handoff) does.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.db.redis import redis_cache

_KEY_PREFIX = "browser:sess:"
_HANDOFF_KEY_PREFIX = "browser:handoff:"


class SessionRegistryEntry(BaseModel):
    """Who owns a browser session, whose conversation it serves and where the host streams its live view."""

    owner: str
    conversation_id: str
    live_ws: str | None
    #: The browser's key; None on an entry from before a chat could hold several: the main one.
    browser: str | None = None

    @property
    def key(self) -> str:
        return self.browser or self.conversation_id


def registry_key(session_id: str) -> str:
    return f"{_KEY_PREFIX}{session_id}"


def handoff_key(handoff_id: str) -> str:
    return f"{_HANDOFF_KEY_PREFIX}{handoff_id}"


async def get_handoff_entry(handoff_id: str) -> SessionRegistryEntry | None:
    """Return the entry of the browser waiting on handoff_id, or None once it waits on it no more."""
    return await redis_cache.get(handoff_key(handoff_id), model=SessionRegistryEntry)


async def get_session_entry(session_id: str) -> SessionRegistryEntry | None:
    """Return the full registry entry (owner, conversation, live-view WS URL), or None if unknown."""
    return await redis_cache.get(registry_key(session_id), model=SessionRegistryEntry)


async def session_owner(session_id: str) -> str | None:
    """Return the user id that owns session_id, or None if it is not registered."""
    entry = await get_session_entry(session_id)
    return entry.owner if entry else None
