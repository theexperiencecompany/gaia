"""A browser paused while it waited on the user, kept so the next run reopens it where it was.

A browser that waits on the user past BROWSER_AWAIT_USER_SECONDS gives
its host context back; what it showed (the page and the values in its fields)
is kept here, and the conversation's next browser
tool reopens a browser on that page and puts the values back. Password values
are never kept: the executor types them again.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.browser_host.wire import FieldValue
from app.constants.browser import BROWSER_PAUSED_PREFIX, BROWSER_PAUSED_SECONDS
from app.constants.chat import ConversationSource
from app.db.redis import redis_cache
from app.services.browser.store import (
    StoppedStep,
    UserStep,
    chat_browser_keys,
    note_named,
)


class PausedBrowser(BaseModel):
    """What a paused browser needs to be reopened as it was."""

    user_id: str
    #: What the chat calls it; None for the main one.
    name: str | None = None
    task: str
    source: ConversationSource | None
    url: str
    fields: list[FieldValue] = Field(default_factory=list)
    secret_names: list[str] = Field(default_factory=list)
    #: The record's user_step, kept so a reopened browser still names the step it waited on.
    user_step: UserStep | None = None
    #: The hand-off it waited on, so that hand-off's lapsed link can ask for the browser back.
    handoff_id: str | None = None
    #: The step the run stopped on for approval, so the user's approval carries to the reopened page.
    stopped: StoppedStep | None = None


def _key(browser: str) -> str:
    return f"{BROWSER_PAUSED_PREFIX}{browser}"


async def save_paused(browser: str, paused: PausedBrowser) -> None:
    await redis_cache.client.set(_key(browser), paused.model_dump_json(), ex=BROWSER_PAUSED_SECONDS)
    await note_named(browser)


async def load_paused(browser: str) -> PausedBrowser | None:
    """Return the browser paused under this key, leaving it paused."""
    raw = await redis_cache.client.get(_key(browser))
    return None if raw is None else PausedBrowser.model_validate_json(raw)


async def take_paused(browser: str) -> PausedBrowser | None:
    """Remove the browser paused under this key and return it, to the one caller that reopens it."""
    raw = await redis_cache.client.getdel(_key(browser))
    return None if raw is None else PausedBrowser.model_validate_json(raw)


async def chat_paused(conversation_id: str) -> dict[str, PausedBrowser]:
    """Return a conversation's paused browsers by key, the main one first."""
    keys = await chat_browser_keys(conversation_id)
    return {key: paused for key in keys if (paused := await load_paused(key)) is not None}
