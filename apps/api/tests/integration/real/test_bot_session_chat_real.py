"""A chat platform session and the conversation it names commit together, on real Postgres.

The session's key to its conversation is checked at commit, so a first message inserts both in
one transaction; a racing first message waits on the session's row and reads the winner's
conversation. Deleting the chat leaves the session, and its next message starts a fresh one.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, patch

from bson import ObjectId
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.users import user_repository
from app.models.user_models import UserDocument
from app.services import bot_service
from app.services.bot_service import BotService
from tests.factories import make_authenticated_user
from tests.helpers import delete_bot_sessions

pytestmark = pytest.mark.service

PLATFORM = "telegram"
PLATFORM_USER_ID = "tg-session-chat-1"
SESSION_KEY = BotService.build_session_key(PLATFORM, PLATFORM_USER_ID, None)
OID = ObjectId("6acc0dac0cc0a00000000201")
USER = make_authenticated_user(user_id=str(OID))


@pytest.fixture(autouse=True)
async def _user() -> AsyncIterator[None]:
    # Deleting the user takes its conversations; their sessions outlive them, so go by hand.
    await user_repository.delete(str(OID))
    await delete_bot_sessions(PLATFORM_USER_ID)
    await user_repository.create(UserDocument(id=str(OID), email="session-chat@gaia.local"))
    yield
    await user_repository.delete(str(OID))
    await delete_bot_sessions(PLATFORM_USER_ID)


async def _conversations(engine: AsyncEngine) -> list[str]:
    async with engine.connect() as connection:
        found = await connection.execute(
            text("SELECT conversation_id FROM conversations WHERE user_id = :u"), {"u": str(OID)}
        )
        return list(found.scalars())


async def _first_message() -> str:
    return await BotService.get_or_create_session(PLATFORM, PLATFORM_USER_ID, None, USER)


async def test_a_first_message_creates_the_session_and_its_conversation(
    pg_engine: AsyncEngine,
) -> None:
    conversation_id = await _first_message()

    session = await bot_session_repository.get_by_session_key(SESSION_KEY)
    assert session is not None and session.conversation_id == conversation_id
    assert await _conversations(pg_engine) == [conversation_id]
    assert await _first_message() == conversation_id


async def test_two_first_messages_at_once_share_one_conversation(pg_engine: AsyncEngine) -> None:
    claimed = await asyncio.gather(*(_first_message() for _ in range(2)))

    assert claimed[0] == claimed[1]
    assert await _conversations(pg_engine) == [claimed[0]]


async def test_a_session_whose_conversation_could_not_be_created_is_not_kept() -> None:
    with (
        patch.object(
            bot_service,
            "create_conversation_service",
            AsyncMock(side_effect=RuntimeError("create failed")),
        ),
        pytest.raises(RuntimeError, match="create failed"),
    ):
        await _first_message()

    assert await bot_session_repository.get_by_session_key(SESSION_KEY) is None


async def test_a_deleted_chat_keeps_its_session_and_the_next_message_starts_a_fresh_one(
    pg_engine: AsyncEngine,
) -> None:
    deleted = await _first_message()
    assert await conversation_repository.delete(deleted, user_id=USER.user_id)
    orphaned = await bot_session_repository.get_by_session_key(SESSION_KEY)
    assert orphaned is not None and orphaned.conversation_id is None

    fresh = await _first_message()

    assert fresh != deleted
    session = await bot_session_repository.get_by_session_key(SESSION_KEY)
    assert session is not None and session.conversation_id == fresh
    assert await _conversations(pg_engine) == [fresh]
    assert await conversation_repository.list_artifacts(fresh, user_id=USER.user_id) == []
