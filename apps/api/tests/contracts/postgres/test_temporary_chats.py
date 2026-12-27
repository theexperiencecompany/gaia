"""Temporary chats on real Postgres and Redis: never listed or indexed, ended when left, and deleted with nothing kept."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.test_notifications_repository import _record
from tests.factories import make_authenticated_user
from tests.helpers import ensure_postgres_conversation
from tests.unit.services.conversation.log_helpers import user
from tests.unit.services.conversation.test_conversation_log_contract import UID

from app.constants.chat import TEMPORARY_CHAT_IDLE, TemporaryChat
from app.db.redis import redis_cache
from app.db.repositories.conversation_entries import EMPTY_LOG_STATE
from app.db.repositories.conversation_sweep import ConversationSweepRepository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.notifications import notification_repository
from app.db.tables.conversations import ConversationRow
from app.db.tables.notifications import NotificationRow
from app.db.vector import memory_chats
from app.models.conversation_log_models import LiveWork
from app.services.conversation import temporary
from app.services.conversation.log_store import ConversationLogStore
from app.utils.errors import NotATemporaryChatError, TemporaryChatEndedError

TEMP, KEPT = "c-temporary", "c-kept"
_WORK = LiveWork(task_id="t1", cause_through=1, answers=(), pending_approvals=())
_WAITING = _WORK.model_copy(update={"pending_approvals": ("a1",)})


async def _set(engine: AsyncEngine, conversation_id: str, **columns: object) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            update(ConversationRow)
            .where(ConversationRow.conversation_id == conversation_id)
            .values(**columns)
        )


async def _work(engine: AsyncEngine, work: LiveWork | None) -> None:
    state = EMPTY_LOG_STATE.model_copy(update={"work": (work,) if work else ()})
    await _set(engine, TEMP, state=state.model_dump(mode="json"))


async def _exists(conversation_id: str) -> bool:
    return await conversation_repository.exists(conversation_id, user_id=UID)


@pytest.fixture
async def chats(pg_engine: AsyncEngine) -> AsyncEngine:
    """Create an ordinary chat and a temporary one."""
    for conversation_id in (TEMP, KEPT):
        await ensure_postgres_conversation(pg_engine, conversation_id, UID)
    await _set(pg_engine, TEMP, temporary=TemporaryChat.WITHOUT_MEMORY.value)
    return pg_engine


@pytest.fixture
def outside() -> Iterator[dict[str, AsyncMock]]:
    """Stand in for the stores beside Postgres and Redis that hold something of a chat."""
    names = ("delete_blobs_at", "delete_session_dir", "delete_checkpoint_threads")
    mocks = {name: AsyncMock() for name in (*names, "stop_conversation")}
    with (
        patch.object(temporary, "delete_blobs_at", mocks["delete_blobs_at"]),
        patch.object(temporary, "delete_session_dir", mocks["delete_session_dir"]),
        patch.object(temporary, "delete_checkpoint_threads", mocks["delete_checkpoint_threads"]),
        patch.object(temporary, "stop_conversation", mocks["stop_conversation"]),
    ):
        yield mocks


async def test_it_is_in_no_list_search_index_or_other_chats_view(
    chats: AsyncEngine, log: ConversationLogStore
) -> None:
    for conversation_id in (TEMP, KEPT):
        await log.append(
            conversation_id,
            UID,
            user(f"u-{conversation_id}").model_copy(update={"text": "the walrus sings"}),
        )
        await _set(chats, conversation_id, starred=False, is_unread=True)

    listed = await conversation_repository.list_active_summaries(UID, skip=0, limit=10)
    found = await conversation_repository.search(UID, pattern="walrus")
    recent = await conversation_repository.recent_for_user(UID, limit=10)
    running = await ConversationSweepRepository().list_running_of(UID, besides="c-other")
    indexed = await memory_chats.unindexed_chats("m", after="", limit=10)

    assert [row.conversation_id for row in listed] == [KEPT]
    assert await conversation_repository.count_unread(UID) == 1
    assert [hit.conversation_id for hit in found.messages] == [KEPT]
    assert [chat.conversation_id for chat in recent] == [KEPT]
    assert [each.head.conversation_id for each in running] == [KEPT]
    assert [chat.conversation_id for chat in indexed] == [KEPT]


async def test_a_message_for_one_is_refused_unless_it_is_open(chats: AsyncEngine) -> None:
    await temporary.refuse_unless_open(TEMP, UID, None)
    await temporary.refuse_unless_open("c-new", UID, TemporaryChat.WITH_MEMORY)

    with pytest.raises(NotATemporaryChatError):
        await temporary.refuse_unless_open(KEPT, UID, TemporaryChat.WITH_MEMORY)
    with pytest.raises(TemporaryChatEndedError):
        await temporary.refuse_unless_open("c-new", UID, None)

    await _set(chats, TEMP, temporary_ended_at=datetime.now(UTC))
    with pytest.raises(TemporaryChatEndedError):
        await temporary.refuse_unless_open(TEMP, UID, TemporaryChat.WITH_MEMORY)


async def test_an_ended_one_goes_with_its_live_copies_and_the_rest_stays(
    chats: AsyncEngine, outside: dict[str, AsyncMock]
) -> None:
    await redis_cache.client.set(f"conv:events:{TEMP}", "said")
    await redis_cache.client.set(f"conv:events:{KEPT}", "said")
    await _set(chats, TEMP, temporary_ended_at=datetime.now(UTC))

    assert await temporary.delete_over_temporary_chats(datetime.now(UTC)) == 1

    assert not await _exists(TEMP)
    assert await _exists(KEPT)
    assert await redis_cache.client.exists(f"conv:events:{TEMP}") == 0
    assert await redis_cache.client.exists(f"conv:events:{KEPT}") == 1
    outside["delete_session_dir"].assert_awaited_once_with(UID, TEMP)
    outside["delete_checkpoint_threads"].assert_awaited_once_with([TEMP])


async def test_its_notifications_go_with_it_and_no_others(chats: AsyncEngine) -> None:
    created = datetime.now(UTC)
    about = {
        "n-temporary": {"request_conversation_id": TEMP},
        "n-details": {"request_details_conversation_id": TEMP},
        "n-kept": {"request_conversation_id": KEPT},
    }
    for notification_id in about:
        await notification_repository.insert_if_absent(
            _record(notification_id, UID, created_at=created)
        )
    async with chats.begin() as connection:
        for notification_id, columns in about.items():
            await connection.execute(
                update(NotificationRow)
                .where(NotificationRow.notification_id == notification_id)
                .values(**columns)
            )

    assert await notification_repository.delete_for_conversation(TEMP, user_id="someone") == 0
    assert await notification_repository.delete_for_conversation(TEMP, user_id=UID) == 2
    async with chats.begin() as connection:
        left = (await connection.execute(select(NotificationRow.notification_id))).scalars().all()
    assert left == ["n-kept"]


async def test_one_left_for_an_hour_ends_and_one_just_used_does_not(
    chats: AsyncEngine, outside: dict[str, AsyncMock]
) -> None:
    now = datetime.now(UTC)
    old = now - TEMPORARY_CHAT_IDLE - timedelta(minutes=1)
    await _set(chats, KEPT, activity_at=old)
    await _set(chats, TEMP, activity_at=now - TEMPORARY_CHAT_IDLE + timedelta(minutes=1))
    assert await temporary.delete_over_temporary_chats(now) == 0

    await _set(chats, TEMP, activity_at=old)
    assert await temporary.delete_over_temporary_chats(now) == 1
    assert (await _exists(TEMP), await _exists(KEPT)) == (False, True)


async def test_an_ended_one_waits_for_its_work_but_stops_work_waiting_on_its_user(
    chats: AsyncEngine, outside: dict[str, AsyncMock]
) -> None:
    await _set(chats, TEMP, temporary_ended_at=datetime.now(UTC))
    await _work(chats, _WORK)
    assert await temporary.delete_over_temporary_chats(datetime.now(UTC)) == 0
    outside["stop_conversation"].assert_not_awaited()

    await _work(chats, _WAITING)
    assert await temporary.delete_over_temporary_chats(datetime.now(UTC)) == 0
    outside["stop_conversation"].assert_awaited_once_with(TEMP, UID)
    assert await _exists(TEMP)

    await _work(chats, None)
    assert await temporary.delete_over_temporary_chats(datetime.now(UTC)) == 1


async def test_a_deletion_that_failed_halfway_is_finished_by_the_next_run(
    chats: AsyncEngine, outside: dict[str, AsyncMock]
) -> None:
    await _set(chats, TEMP, temporary_ended_at=datetime.now(UTC))
    outside["delete_blobs_at"].side_effect = [RuntimeError("store is down"), None]

    assert await temporary.delete_over_temporary_chats(datetime.now(UTC)) == 0
    assert await _exists(TEMP)
    assert await temporary.delete_over_temporary_chats(datetime.now(UTC)) == 1
    assert not await _exists(TEMP)


async def test_deleting_every_chat_ends_the_temporary_ones_too(
    chats: AsyncEngine, outside: dict[str, AsyncMock]
) -> None:
    person = make_authenticated_user(user_id=UID)
    with patch.object(temporary, "delete_all_conversations", AsyncMock()) as rest:
        await temporary.end_or_delete_all_conversations(person)
    rest.assert_awaited_once_with(person)
    await temporary.delete_over_temporary_chats(datetime.now(UTC))
    assert not await _exists(TEMP)
