"""A browser paused while it waited on the user, kept so the next run reopens it where it was.

A browser that waits on the user past BROWSER_NATIVE_AWAIT_USER_SECONDS gives
its host context back; what it showed (the page, the values in its fields, the
values the executor guessed) is kept here, and the conversation's next browser
tool reopens a browser on that page and puts the values back. Password values
are never kept: the executor types them again.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.constants.browser_native import BROWSER_NATIVE_PAUSED_PREFIX, BROWSER_NATIVE_PAUSED_SECONDS
from app.constants.chat import ConversationSource
from app.db.redis import redis_cache
from app.services.browser.native.driver.page import FieldValue


class PausedBrowser(BaseModel):
    """What a paused browser needs to be reopened as it was."""

    user_id: str
    task: str
    source: ConversationSource | None
    url: str
    fields: list[FieldValue] = Field(default_factory=list)
    guesses: dict[str, str] = Field(default_factory=dict)
    secret_names: list[str] = Field(default_factory=list)


def _key(conversation_id: str) -> str:
    return f"{BROWSER_NATIVE_PAUSED_PREFIX}{conversation_id}"


async def save_paused(conversation_id: str, paused: PausedBrowser) -> None:
    await redis_cache.client.set(
        _key(conversation_id), paused.model_dump_json(), ex=BROWSER_NATIVE_PAUSED_SECONDS
    )


async def take_paused(conversation_id: str) -> PausedBrowser | None:
    """Remove the conversation's paused browser and return it, to the one caller that reopens it."""
    raw = await redis_cache.client.getdel(_key(conversation_id))
    return None if raw is None else PausedBrowser.model_validate_json(raw)
