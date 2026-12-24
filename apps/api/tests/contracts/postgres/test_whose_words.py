"""What the user typed is found again for work GAIA does later, and who worded a task is kept with it."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.tasks import TaskAssignee, TaskOrigin
from app.db.repositories.conversation_log import ConversationLogRepository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.tasks import task_repository
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import Notice, UserMessage
from app.models.conversation_models import ConversationDocument
from app.models.task_models import TaskExtras
from app.schemas.tasks import TaskCreateRequest, TaskUpdateRequest
from app.services.conversation.log_store import ConversationLogStore
from app.services.hil.their_words import ByGaia, words_for_task
from app.services.tasks import writing

ME, OTHER = "6812f0b3c9a14e2b7d5a9c01", "6812f0b3c9a14e2b7d5a9c02"
NOW = datetime.now(UTC)
#: Has the user type something in a chat, and returns the entry's number.
Say = Callable[..., Awaitable[int]]


@pytest.fixture
async def say(pg_engine: AsyncEngine, make_user: MakeUser) -> Say:
    """Two users, one with a chat of their own and one GAIA works in; returns how something is said in one."""
    for user in (ME, OTHER):
        await make_user(user)
    for chat, source in (("chat", "web"), ("elsewhere", "web"), ("gaias", "background")):
        await conversation_repository.create(
            ConversationDocument.model_validate(
                {
                    "user_id": ME,
                    "conversation_id": chat,
                    "description": "Chat",
                    "source": source,
                    "createdAt": NOW - timedelta(days=1),
                }
            )
        )

    async def _say(chat: str, words: str, at: datetime = NOW) -> int:
        log = ConversationLogStore(ConversationLogRepository(), lambda: at)
        said = UserMessage(id=f"u-{words}", text=words, surface=ConversationSource.WEB)
        return (await log.append(chat, ME, said)).logged.seq

    return _say


async def test_what_they_typed_is_read_up_to_an_entry_the_last_few_oldest_first(say: Say) -> None:
    # A clock that jumps about changes nothing: the log's own order is what counts.
    placed = {
        words: await say("chat", words, NOW - timedelta(hours=hours))
        for words, hours in (("first", 1), ("second", 0), ("third", 2), ("later", 3))
    }
    await say("elsewhere", "other chat")
    log = ConversationLogStore(ConversationLogRepository(), lambda: NOW)
    await log.append("elsewhere", ME, Notice(id="n1", text="GAIA wrote this", origin="t"))

    said = conversation_repository.said_by_user
    third = placed["third"]
    assert await said(ME, "chat", through=third, limit=2) == ["second", "third"]
    assert await said(ME, "chat", through=third, limit=9) == ["first", "second", "third"]
    # GAIA's own entries, the newest here, take no place among the few.
    assert await said(ME, "elsewhere", through=9, limit=1) == ["other chat"]
    assert await said(OTHER, "chat", through=9, limit=9) == []

    head = conversation_repository.log_head
    assert await head("chat", user_id=ME) == placed["later"]
    assert await head("chat", user_id=OTHER) == 0
    assert await head("gaias", user_id=ME) == 0


async def _make(origin: TaskOrigin, chat: str | None = None) -> str:
    made = await writing.create_task(
        ME,
        TaskCreateRequest(title="Digest", assignee=TaskAssignee.GAIA),
        "UTC",
        extras=TaskExtras(origin=origin, source_conversation_id=chat),
    )
    return made.id


async def _edit(task_id: str, by_gaia: ByGaia | None = None, **changed: object) -> None:
    request = TaskUpdateRequest.model_validate(changed)
    await writing.update_task(ME, task_id, request, "UTC", by_gaia=by_gaia)


async def _words(task_id: str) -> tuple[str, ...]:
    task = await task_repository.get(task_id, user_id=ME)
    assert task is not None
    return await words_for_task(task)


THEIRS = ("Task: Digest",)


@pytest.mark.parametrize("origin", [each for each in TaskOrigin if each is not TaskOrigin.CHAT])
async def test_one_they_made_or_chose_is_theirs_until_gaia_rewords_it(
    say: Say, origin: TaskOrigin
) -> None:
    await say("chat", "send it to Bob too")
    made = await _make(origin)
    assert await _words(made) == THEIRS

    # The same title again, or any other field, rewords nothing.
    await _edit(made, ByGaia("gaias"), title="Digest", body="p2")
    assert await _words(made) == THEIRS

    await _edit(made, ByGaia("chat"), title="Mail Bob the news")
    assert await _words(made) == ("send it to Bob too",)

    # On its own it says nothing new for them: what they typed stands, and the title never does.
    await _edit(made, ByGaia("gaias"), title="Mail everyone")
    assert await _words(made) == ("send it to Bob too",)

    # Saving something else leaves GAIA's words GAIA's; wording it again makes it theirs.
    await _edit(made, body="p3", title="Mail everyone")
    assert await _words(made) == ("send it to Bob too",)
    await _edit(made, title="My digest")
    assert await _words(made) == ("Task: My digest",)


async def test_one_of_theirs_gaia_retitles_on_its_own_stands_on_nothing(say: Say) -> None:
    await say("chat", "send it to Bob too")
    made = await _make(TaskOrigin.APP, "chat")
    await _edit(made, ByGaia("gaias"), title="Mail everyone")
    assert await _words(made) == ()


async def test_one_gaia_makes_stands_on_what_they_typed_in_that_chat(say: Say) -> None:
    await say("chat", "news to me every morning")
    in_chat = await _make(TaskOrigin.CHAT, "chat")
    # What they type once it is made is about something else.
    await say("chat", "yes to all")
    assert await _words(in_chat) == ("news to me every morning",)
    assert await _words(await _make(TaskOrigin.CHAT, "gaias")) == ()

    # They delete the chat: what they typed there is gone, for this too.
    assert await conversation_repository.delete("chat", user_id=ME)
    assert await _words(in_chat) == ()


async def test_only_the_user_handing_it_over_makes_the_title_theirs(say: Say) -> None:
    made = await _make(TaskOrigin.CHAT, "gaias")
    await _edit(made, assignee="user")
    await _edit(made, ByGaia("gaias"), assignee="gaia")
    assert await _words(made) == ()
    await _edit(made, assignee="gaia")
    assert await _words(made) == ()

    await _edit(made, assignee="user")
    await _edit(made, assignee="gaia")
    assert await _words(made) == THEIRS


async def test_a_row_that_does_not_say_who_worded_it_stands_on_nothing(
    pg_engine: AsyncEngine, say: Say
) -> None:
    made = await _make(TaskOrigin.APP)
    async with pg_engine.begin() as connection:
        await connection.execute(text("UPDATE tasks SET worded_through_seq = DEFAULT"))
    assert await _words(made) == ()
