"""A chat platform session and its conversation are created together, and go together."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.unit.services.conversation.test_conversation_log_contract import UID

from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversations import conversation_repository
from app.models.user_models import AuthenticatedUser
from app.services.bot_service import BotService

_PLATFORM = "telegram"
_PLATFORM_USER = "tg-1"


@pytest.fixture(autouse=True)
def _no_analytics() -> Iterator[None]:
    with patch("app.services.conversation_service.capture"):
        yield


async def _count(engine: AsyncEngine, table: str) -> object:
    async with engine.connect() as connection:
        sql = {
            "conversations": "SELECT count(*) FROM conversations",
            "bot_sessions": "SELECT count(*) FROM bot_sessions",
        }
        return (await connection.execute(text(sql[table]))).scalar()


async def _session(user: AuthenticatedUser) -> str:
    return await BotService.get_or_create_session(_PLATFORM, _PLATFORM_USER, None, user, is_dm=True)


async def test_a_first_message_creates_the_conversation_its_session_names(
    make_user: MakeUser,
) -> None:
    """Regression: the session was claimed before its conversation existed, which the key refuses."""
    user = AuthenticatedUser(user_id=await make_user(UID))

    conversation_id = await _session(user)

    assert await conversation_repository.exists(conversation_id, user_id=UID)
    session = await bot_session_repository.get_by_conversation_id(conversation_id)
    assert session is not None and session.platform_user_id == _PLATFORM_USER
    assert await _session(user) == conversation_id


async def test_racing_first_messages_share_one_conversation(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    user = AuthenticatedUser(user_id=await make_user(UID))

    conversation_ids = await asyncio.gather(*(_session(user) for _ in range(5)))

    assert len(set(conversation_ids)) == 1
    assert (await _count(pg_engine, "conversations"), await _count(pg_engine, "bot_sessions")) == (
        1,
        1,
    )


async def test_a_deleted_chat_takes_its_session_and_the_next_message_starts_a_new_one(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    user = AuthenticatedUser(user_id=await make_user(UID))
    first = await _session(user)

    assert await conversation_repository.delete(first, user_id=UID)
    assert await _count(pg_engine, "bot_sessions") == 0

    second = await _session(user)
    assert second != first
    assert await conversation_repository.exists(second, user_id=UID)
