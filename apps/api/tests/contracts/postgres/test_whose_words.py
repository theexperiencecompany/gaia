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
from app.services.hil.their_words import ByGaia, TheirWords, words_for_task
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

    async def said(user_id: str, chat: str, *, through: int, limit: int) -> list[str]:
        found = await conversation_repository.turns_through(
            user_id, chat, through=through, limit=limit
        )
        return [entry.entry.text for entry in found if isinstance(entry.entry, UserMessage)]

    third = placed["third"]
    assert await said(ME, "chat", through=third, limit=2) == ["second", "third"]
    assert await said(ME, "chat", through=third, limit=9) == ["first", "second", "third"]
    # Entries that are nobody's turn, the newest here, take no place among the few.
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
    return (await words_for_task(task)).typed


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
    assert await _words(made) == (*THEIRS, "send it to Bob too")

    # On its own it says nothing new for them: what they wrote and typed stands, its title never does.
    await _edit(made, ByGaia("gaias"), title="Mail everyone")
    assert await _words(made) == (*THEIRS, "send it to Bob too")

    # Saving something else leaves GAIA's words GAIA's; wording it again makes it theirs.
    await _edit(made, body="p3", title="Mail everyone")
    assert await _words(made) == (*THEIRS, "send it to Bob too")
    await _edit(made, title="My digest")
    assert await _words(made) == ("Task: My digest",)


async def test_a_title_gaia_rewords_on_its_own_takes_only_the_title_from_them(say: Say) -> None:
    """Regression: a rename dropped what they had asked for, and the work asked every week."""
    await say("chat", "send it to Bob too")
    made = await _make(TaskOrigin.APP, "chat")
    await _edit(made, ByGaia("gaias"), title="Mail everyone")
    # Never what they typed there before: it was about something else.
    assert await _words(made) == THEIRS


@pytest.mark.parametrize("title", ["Digest", "Digest, again"], ids=["same title", "new title"])
async def test_finished_work_gaia_reopens_keeps_nothing_they_said_for_the_old(
    say: Say, title: str
) -> None:
    """Regression: a new mail on the thread reopened it, and the old "accept any date" still let it act."""
    await say("chat", "answer Acme, accept any date they offer")
    asked, theirs = await _make(TaskOrigin.CHAT, "chat"), await _make(TaskOrigin.APP)
    for made in (asked, theirs):
        await _edit(made, is_done=True)
        await _edit(made, ByGaia("gaias"), is_done=False, title=title)
        assert await _words(made) == ()

    await say("elsewhere", "tell Acme no")
    await _edit(asked, is_done=True)
    await _edit(asked, ByGaia("elsewhere"), is_done=False)
    assert await _words(asked) == ("tell Acme no",)


async def test_only_opening_finished_work_again_makes_it_new(say: Say) -> None:
    await say("chat", "answer Acme, accept any date they offer")
    asked = await _make(TaskOrigin.CHAT, "chat")
    # Open all along, and then finished but left so.
    await _edit(asked, ByGaia("gaias"), is_done=False)
    await _edit(asked, is_done=True)
    await _edit(asked, ByGaia("gaias"), priority="low")
    assert await _words(asked) == ("answer Acme, accept any date they offer",)


async def test_work_they_reopen_themselves_stands_on_what_it_stood_on(say: Say) -> None:
    await say("chat", "answer Acme, accept any date they offer")
    asked = await _make(TaskOrigin.CHAT, "chat")
    for is_done in (True, False):
        await _edit(asked, is_done=is_done)
    assert await _words(asked) == ("answer Acme, accept any date they offer",)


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


async def test_the_judge_reads_what_they_were_shown_beside_what_they_typed(say: Say) -> None:
    await say("chat", "yes, do that")
    task = await task_repository.get(await _make(TaskOrigin.CHAT, "chat"), user_id=ME)
    assert task is not None
    assert await words_for_task(task) == TheirWords(
        ("yes, do that",), ({"speaker": "user", "text": "yes, do that"},)
    )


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
