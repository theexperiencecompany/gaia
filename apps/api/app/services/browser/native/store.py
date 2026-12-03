"""A conversation's live browser as Redis holds it, so any process can reattach to it.

The record names the host context (its id, CDP endpoint and host) and what the
browser has shown so far (its step count, its photos for the recap). Its TTL is
the idle window: every tool call refreshes it, and a record that lapses is a
browser nobody uses any more, which its renewer then releases. Secrets never
leave the process that was given them.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.constants.browser import BrowserEngine
from app.constants.browser_native import BROWSER_NATIVE_IDLE_SECONDS, BROWSER_NATIVE_RECORD_PREFIX
from app.db.redis import redis_cache
from app.services.browser.exceptions import BrowserUnavailableError


class NativeBrowserRecord(BaseModel):
    """One conversation's live browser context on its host."""

    user_id: str
    session_id: str
    cdp_url: str
    host_url: str
    engine: BrowserEngine
    fortress: bool
    start_domain: str | None = None
    login_domains: list[str] = Field(default_factory=list)
    #: Epoch seconds browser_open opened it at, for the run's duration.
    opened_at: float
    #: Cards shown so far: the next step card's index.
    steps: int = 0
    #: Every step photo's URL, in order, for the recap.
    shots: list[str] = Field(default_factory=list)
    #: Field label -> value the executor guessed, said in every result until it reports them.
    guesses: dict[str, str] = Field(default_factory=dict)


def _key(conversation_id: str) -> str:
    return f"{BROWSER_NATIVE_RECORD_PREFIX}{conversation_id}"


async def save_record(conversation_id: str, record: NativeBrowserRecord) -> None:
    """Write the record and restart its idle window; raise when Redis did not take it."""
    if not await redis_cache.set(_key(conversation_id), record, ttl=BROWSER_NATIVE_IDLE_SECONDS):
        raise BrowserUnavailableError(
            "Could not record the live browser (storage unavailable)."  # pragma: no mutate
        )


async def load_record(conversation_id: str) -> NativeBrowserRecord | None:
    """Return the conversation's live browser, or None when none is open or it went idle.

    Read off the client itself, so a Redis failure raises: read as "no record", it
    released a healthy browser and opened a second one.
    """
    raw = await redis_cache.client.get(_key(conversation_id))
    return None if raw is None else NativeBrowserRecord.model_validate_json(raw)


async def delete_record(conversation_id: str) -> None:
    await redis_cache.delete(_key(conversation_id))
