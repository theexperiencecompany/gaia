"""What the user typed is found again for work GAIA does later, and who worded a workflow is kept with it."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
import importlib
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.workflows import WorkflowDelivery
from app.db.repositories.conversation_log import ConversationLogRepository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.workflows import workflow_repository
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import Notice, UserMessage
from app.models.conversation_models import ConversationDocument
from app.models.todo_models import TodoDocument, TodoUpdate
from app.models.workflow_models import (
    CreateWorkflowRequest,
    SystemWorkflowDefinition,
    TriggerConfig,
    TriggerType,
    UpdateWorkflowRequest,
    WorkflowDocument,
    WorkflowOrigin,
    WorkflowStep,
)
from app.services.conversation.log_store import ConversationLogStore
from app.services.hil.their_words import words_for_todo, words_for_workflow
from app.services.tracked_todo_service import TrackedTodoService
from app.services.workflow import service
from app.services.workflow.service import ByGaia, WorkflowService

ME, OTHER = "6812f0b3c9a14e2b7d5a9c01", "6812f0b3c9a14e2b7d5a9c02"
NOW = datetime.now(UTC)
STEP = WorkflowStep(id="s1", title="step", category="gmail", description="d")
MANUAL = TriggerConfig(type=TriggerType.MANUAL)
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


async def test_a_todo_keeps_where_the_chat_stood_when_gaia_made_it(say: Say) -> None:
    with (
        patch("app.services.todos.todo_service.store_todo_embedding", new_callable=AsyncMock),
        patch("app.services.todos.todo_service.schedule_user_todos_sync"),
        patch("app.services.tracked_todo_service.update_canvas_embedding", new_callable=AsyncMock),
        patch("app.services.tracked_todo_service.schedule_gaia_tasks_sync"),
    ):
        await say("chat", "chase the plumber")
        made = await TrackedTodoService.create_tracked_todo(
            ME,
            "Email the plumber",
            source_conversation_id="chat",
            schedule=TodoUpdate(recurrence="daily", scheduled_at=NOW + timedelta(days=1)),
        )
    await say("chat", "yes to everything")
    todo = await todo_repository.get(made.todo.id, user_id=ME)
    assert todo is not None
    assert await words_for_todo(todo) == ("chase the plumber",)

    # They delete the chat: what they typed there is gone, for this too.
    assert await conversation_repository.delete("chat", user_id=ME)
    left = await todo_repository.get(made.todo.id, user_id=ME)
    assert left is not None
    assert await words_for_todo(left) == ()


@pytest.fixture
def _no_brief_to_miss(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _nothing(*_: object, **__: object) -> None:
        return None

    monkeypatch.setattr(service, "refuse_a_missing_brief", _nothing)
    monkeypatch.setattr(service, "release_on_tell_me_now", _nothing)


async def _make(created_via: WorkflowOrigin, chat: str | None = None) -> str:
    made = await WorkflowService.create_workflow(
        CreateWorkflowRequest(
            title="Digest",
            description="Mail me the news",
            prompt="p",
            steps=[STEP],
            trigger_config=MANUAL,
            delivery=WorkflowDelivery.NOW,
        ),
        ME,
        created_via=created_via,
        source_conversation_id=chat,
    )
    assert made.id is not None
    return made.id


async def _edit(workflow_id: str, by_gaia: ByGaia | None = None, **changed: str) -> None:
    request = UpdateWorkflowRequest.model_validate(changed)
    assert await WorkflowService.update_workflow(workflow_id, request, ME, by_gaia=by_gaia)


THEIRS = ("Scheduled workflow: Digest. Mail me the news",)


@pytest.mark.usefixtures("_no_brief_to_miss")
class TestWhoWordedAWorkflow:
    async def test_one_from_the_editor_is_the_users_until_gaia_rewords_it(self, say: Say) -> None:
        await say("chat", "send it to Bob too")
        made = await _make(WorkflowOrigin.USER_CREATED)
        assert await words_for_workflow(made, ME) == THEIRS

        # The same words again, or any other field, rewords nothing.
        await _edit(made, ByGaia("gaias"), title="Digest", prompt="p2")
        assert await words_for_workflow(made, ME) == THEIRS

        await _edit(made, ByGaia("chat"), description="Mail Bob the news")
        assert await words_for_workflow(made, ME) == ("send it to Bob too",)

        await _edit(made, ByGaia("gaias"), title="Mail everyone")
        assert await words_for_workflow(made, ME) == ()

        # Saving something else leaves GAIA's words GAIA's; wording it again makes it theirs.
        await _edit(made, prompt="p3", title="Mail everyone")
        assert await words_for_workflow(made, ME) == ()
        await _edit(made, title="My digest", description="Mail me")
        assert await words_for_workflow(made, ME) == ("Scheduled workflow: My digest. Mail me",)

    async def test_one_gaia_makes_stands_on_what_they_typed_in_that_chat(self, say: Say) -> None:
        await say("chat", "news to me every morning")
        in_chat = await _make(WorkflowOrigin.CHAT_AGENT, "chat")
        assert await words_for_workflow(in_chat, ME) == ("news to me every morning",)
        # What they type once it is made is about something else.
        await say("chat", "yes to all")
        assert await words_for_workflow(in_chat, ME) == ("news to me every morning",)

        assert await words_for_workflow(await _make(WorkflowOrigin.CHAT_AGENT, "gaias"), ME) == ()
        assert await words_for_workflow(in_chat, OTHER) == ()

    async def test_a_system_workflow_put_back_as_code_has_it_is_worded_by_code(
        self, say: Say
    ) -> None:
        made = await workflow_repository.create(
            WorkflowDocument(
                user_id=ME,
                title="Reworded",
                prompt="p",
                steps=[STEP],
                trigger_config=MANUAL,
                delivery=WorkflowDelivery.NOW,
                worded_through_seq=3,
            )
        )
        await workflow_repository.reset_system_workflow(
            made.id,
            SystemWorkflowDefinition(
                title="Digest",
                description="Mail me the news",
                prompt="p",
                steps=[STEP],
                trigger_config=MANUAL,
                composio_trigger_ids=[],
            ),
        )
        assert await words_for_workflow(made.id, ME) == THEIRS


async def test_what_was_there_before_is_placed_once_migrated(
    pg_engine: AsyncEngine, say: Say
) -> None:
    ids: dict[str, str] = {}
    typed = await say("chat", "chase the plumber")
    for name, created_via, key, chat in (
        ("unknown", None, None, None),
        ("from a chat", WorkflowOrigin.CHAT_AGENT, None, "chat"),
        ("from no known chat", WorkflowOrigin.CHAT_AGENT, None, None),
        ("the user's", WorkflowOrigin.USER_CREATED, None, None),
        ("code's", None, "gmail:digest", None),
    ):
        made = await workflow_repository.create(
            WorkflowDocument(
                user_id=ME,
                title=name,
                prompt="p",
                steps=[STEP],
                trigger_config=MANUAL,
                delivery=WorkflowDelivery.NOW,
                created_via=created_via,
                system_workflow_key=key,
                source_conversation_id=chat,
                created_at=NOW,
            )
        )
        ids[made.id] = name
    todo = await todo_repository.create(
        TodoDocument(user_id=ME, title="Email", source_conversation_id="chat", created_at=NOW)
    )
    earlier = await todo_repository.create(
        TodoDocument(
            user_id=ME,
            title="Earlier",
            source_conversation_id="chat",
            created_at=NOW - timedelta(hours=1),
        )
    )
    migration = importlib.import_module("app.db.migrations.versions.0025_whose_words")
    async with pg_engine.begin() as connection:
        # As the new columns find them.
        await connection.execute(text("UPDATE workflows SET worded_through_seq = DEFAULT"))
        await connection.execute(text(migration.NOT_WORDED_BY_GAIA))
        await connection.execute(text(migration.WORKFLOWS_MADE_BEFORE))
        await connection.execute(text(migration.TODOS_MADE_BEFORE))
        found = await connection.execute(text("SELECT id, worded_through_seq FROM workflows"))
        assert {ids[row.id]: row.worded_through_seq for row in found} == {
            "unknown": 0,
            "from a chat": typed,
            "from no known chat": 0,
            "the user's": None,
            "code's": None,
        }
    placed = {each: (await todo_repository.get(each, user_id=ME)) for each in (todo.id, earlier.id)}
    assert [each.worded_through_seq for each in placed.values() if each] == [typed, None]
