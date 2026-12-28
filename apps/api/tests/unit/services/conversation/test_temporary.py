"""How a temporary chat ends: what starts its deletion, in which order it goes, and who is told."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.chat import TEMPORARY_CHAT_BATCH, TEMPORARY_CHAT_IDLE, ConversationSource
from app.constants.fixed_messages import TEMPORARY_CHAT_OVER
from app.constants.notifications import ProactiveMessageClass
from app.db.repositories.conversation_temporary import OverChat
from app.models.bot_models import BotSessionDocument
from app.services.conversation import temporary
from app.services.delivery.chat_channel import ChatChannel
from tests.factories import make_authenticated_user
from tests.helpers import captured_wide_event

USER, CHAT = "u1", "c-temp"
PERSON = make_authenticated_user(user_id=USER)
DONE = OverChat(conversation_id=CHAT, user_id=USER, is_working=False, awaits_approval=False)
SESSION = BotSessionDocument(
    session_key="telegram:77:77",
    conversation_id=CHAT,
    platform="telegram",
    platform_user_id="77",
)


@dataclass
class World:
    repo: MagicMock
    spawn: MagicMock
    post: AsyncMock
    session: AsyncMock
    stop: AsyncMock
    storage: AsyncMock
    order: list[tuple[object, ...]] = field(default_factory=list)


@pytest.fixture
def world() -> Iterator[World]:
    order: list[tuple[object, ...]] = []

    def step(name: str) -> AsyncMock:
        def note(*args: object, **kwargs: object) -> None:
            order.append((name, *args, *kwargs.values()))

        return AsyncMock(side_effect=note)

    w = World(
        repo=MagicMock(end=AsyncMock(return_value=DONE), end_idle=AsyncMock(), ids_of=AsyncMock()),
        spawn=MagicMock(),
        post=step("tell"),
        session=AsyncMock(return_value=None),
        stop=AsyncMock(),
        storage=step("storage"),
        order=order,
    )
    with (
        patch.object(temporary, "temporary_chat_repository", w.repo),
        patch.object(temporary, "spawn_logged_task", w.spawn),
        patch.object(temporary, "post_to_platform_chat", w.post),
        patch.object(temporary, "require_owner", AsyncMock(return_value=PERSON)) as owner,
        patch.object(temporary.bot_session_repository, "get_by_conversation_id", w.session),
        patch.object(temporary, "stop_conversation", w.stop),
        patch.object(temporary, "revoke_conversation_links", step("links")),
        patch.object(temporary, "delete_conversation_storage", w.storage),
        patch.object(temporary, "_delete_live_copies", step("live copies")),
        patch.object(temporary, "_delete_rows", step("rows")),
    ):
        yield w
        assert all(call.args == (USER,) for call in owner.await_args_list)


ERASED = [
    ("links", USER, CHAT),
    ("storage", USER, CHAT),
    ("live copies", CHAT),
    ("rows", CHAT, USER),
]


async def test_ending_one_starts_its_deletion_and_answers_at_once(world: World) -> None:
    assert await temporary.end_temporary_chat(CHAT, USER) is True

    world.repo.end.assert_awaited_once_with(CHAT, user_id=USER)
    world.spawn.assert_called_once()
    name, deletion = world.spawn.call_args.args
    assert name == "temporary_chat_delete"
    assert world.spawn.call_args.kwargs == {"conversation_id": CHAT}
    assert world.order == []
    await deletion
    assert world.order == ERASED


async def test_ending_an_ordinary_chat_does_nothing(world: World) -> None:
    world.repo.end.return_value = None
    assert await temporary.end_temporary_chat(CHAT, USER) is False
    world.spawn.assert_not_called()


async def test_deleting_a_chat_ends_a_temporary_one_and_deletes_any_other(world: World) -> None:
    with patch.object(temporary, "delete_conversation", AsyncMock()) as delete:
        ended = await temporary.end_or_delete_conversation(CHAT, PERSON)
        world.spawn.call_args.args[1].close()
        world.repo.end.assert_awaited_once_with(CHAT, user_id=USER)
        assert (ended.message, ended.conversation_id) == ("Temporary chat ended", CHAT)
        delete.assert_not_awaited()

        world.repo.end.return_value = None
        assert await temporary.end_or_delete_conversation(CHAT, PERSON) is delete.return_value
        delete.assert_awaited_once_with(CHAT, PERSON)


async def test_deleting_every_chat_ends_each_temporary_one_first(world: World) -> None:
    world.repo.ids_of.return_value = ["c-1", "c-2"]
    with patch.object(temporary, "delete_all_conversations", AsyncMock()) as rest:
        answer = await temporary.end_or_delete_all_conversations(PERSON)
    for call in world.spawn.call_args_list:
        call.args[1].close()
    world.repo.ids_of.assert_awaited_once_with(USER)
    assert [call.args for call in world.repo.end.await_args_list] == [("c-1",), ("c-2",)]
    rest.assert_awaited_once_with(PERSON)
    assert answer is rest.return_value


async def test_one_run_ends_the_idle_and_counts_what_went_past_a_failure(world: World) -> None:
    chats = [OverChat(f"c-{n}", USER, is_working=False, awaits_approval=False) for n in range(3)]
    world.repo.list_over = AsyncMock(return_value=chats)
    world.storage.side_effect = [None, RuntimeError("store is down"), None]
    now = datetime(2026, 12, 28, 12, tzinfo=UTC)

    async with captured_wide_event() as event:
        assert await temporary.delete_over_temporary_chats(now) == 2

    world.repo.end_idle.assert_awaited_once_with(now - TEMPORARY_CHAT_IDLE)
    world.repo.list_over.assert_awaited_once_with(TEMPORARY_CHAT_BATCH)
    (failed,) = event["errors"]
    assert (failed["conversation_id"], failed["error_type"], failed["error"]) == (
        "c-1",
        "RuntimeError",
        "store is down",
    )
    assert "next run tries again" in failed["msg"]


async def test_someone_still_in_a_chat_app_is_told_it_is_over(world: World) -> None:
    world.session.return_value = SESSION
    world.repo.list_over = AsyncMock(return_value=[DONE])

    await temporary.delete_over_temporary_chats(datetime.now(UTC))

    # Told only once the rows are gone, or the message would land in the chat being deleted.
    assert [step[0] for step in world.order] == [*(step[0] for step in ERASED), "tell"]
    world.session.assert_awaited_once_with(CHAT)
    assert world.post.await_args is not None
    told = world.post.await_args.kwargs
    assert told["user"] == PERSON
    assert told["channel"] == ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="77")
    assert told["message"].model_dump() == {
        "notice_id": f"temporary-over:{CHAT}",
        "text": TEMPORARY_CHAT_OVER,
        "origin": "temporary_chat",
        "message_class": ProactiveMessageClass.USER_TRIGGERED,
        "image_url": None,
        "links": (),
    }


async def test_its_notifications_are_deleted_with_its_row() -> None:
    with (
        patch.object(
            temporary.notification_repository, "delete_for_conversation", AsyncMock()
        ) as notices,
        patch.object(temporary.conversation_repository, "delete", AsyncMock()) as row,
    ):
        await temporary._delete_rows(CHAT, USER)
    notices.assert_awaited_once_with(CHAT, user_id=USER)
    row.assert_awaited_once_with(CHAT, user_id=USER)
