"""Folding the todo question fields into ask_user questions, over real Mongo: one way to ask, and nothing left behind."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
import uuid

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorCollection
import pytest

from app.constants.todos import WaitingOn
from app.models.todo_models import TodoDocument
from app.services.question_service import open_todo_questions
from scripts import fold_todo_questions as migration

pytestmark = pytest.mark.service

USER = "6812f0b3c9a14e2b7d5a91cc"
ASKING = ObjectId("6acc0dac0cc0a00000000301")
NO_CHAT = ObjectId("6acc0dac0cc0a00000000302")
DONE = ObjectId("6acc0dac0cc0a00000000303")
ON_TIME = ObjectId("6acc0dac0cc0a00000000304")
QUESTION = "Share the Hospitality Program Tasks database with GAIA?"
OLD_FIELDS = {
    "question": QUESTION,
    "if_no_reply": "ask_again",
    "default_action": "use the first one",
    "reasks_used": 1,
    "hold_checks": 2,
}


@dataclass
class Collections:
    todos: AsyncIOMotorCollection
    conversations: AsyncIOMotorCollection
    waits: AsyncIOMotorCollection


@pytest.fixture
async def stores(mongo_db, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Collections]:
    """Point the migration and the waits repository at fresh collections."""
    suffix = uuid.uuid4().hex
    found = Collections(
        todos=mongo_db[f"todos_fold_{suffix}"],
        conversations=mongo_db[f"conversations_fold_{suffix}"],
        waits=mongo_db[f"waits_fold_{suffix}"],
    )
    monkeypatch.setattr(migration, "todos_collection", found.todos)
    monkeypatch.setattr(migration, "conversations_collection", found.conversations)
    monkeypatch.setattr(migration, "waits_collection", found.waits)
    monkeypatch.setattr("app.db.repositories.base.get_async_collection", lambda _name: found.waits)
    yield found
    for collection in (found.todos, found.conversations, found.waits):
        await collection.drop()


async def _seed(stores: Collections) -> None:
    await stores.todos.insert_many(
        [
            {"_id": ASKING, "user_id": USER, "waiting_on": "user", **OLD_FIELDS},
            {"_id": NO_CHAT, "user_id": USER, "waiting_on": "user", **OLD_FIELDS},
            {"_id": DONE, "user_id": USER, "waiting_on": "user", "completed": True, **OLD_FIELDS},
            {"_id": ON_TIME, "user_id": USER, "waiting_on": "time", "reasks_used": 0},
        ]
    )
    await stores.conversations.insert_many(
        [
            {"conversation_id": "asking-chat", "user_id": USER, "todo_id": str(ASKING)},
            {"conversation_id": "done-chat", "user_id": USER, "todo_id": str(DONE)},
        ]
    )


async def test_a_dry_run_counts_and_writes_nothing(stores: Collections) -> None:
    await _seed(stores)
    before = [doc async for doc in stores.todos.find({})]

    assert await migration.migrate(apply=False) == 4

    assert [doc async for doc in stores.todos.find({})] == before
    assert await stores.waits.count_documents({}) == 0


async def test_an_open_todos_question_becomes_its_ask_and_the_old_fields_go(
    stores: Collections,
) -> None:
    await _seed(stores)

    assert await migration.migrate(apply=True) == 4

    # The briefing and the todo list read the todo as waiting on this question.
    assert await open_todo_questions(USER) == {str(ASKING): QUESTION}
    waiting = {str(doc["_id"]): doc.get("waiting_on") async for doc in stores.todos.find({})}
    assert waiting == {
        str(ASKING): "time",
        str(NO_CHAT): "time",
        str(DONE): "time",
        str(ON_TIME): "time",
    }
    for field in OLD_FIELDS:
        assert await stores.todos.count_documents({field: {"$exists": True}}) == 0


async def test_a_second_run_finds_nothing_left_to_fold(stores: Collections) -> None:
    await _seed(stores)
    await migration.migrate(apply=True)
    first = [doc async for doc in stores.waits.find({}, {"_id": 0, "created_at": 0})]

    assert await migration.migrate(apply=True) == 0

    assert [doc async for doc in stores.waits.find({}, {"_id": 0, "created_at": 0})] == first


async def test_what_the_previous_release_writes_meanwhile_reads_as_time_and_folds_next_run(
    stores: Collections,
) -> None:
    """The previous release serves while the fold runs; the next release's contract folds again."""
    await _seed(stores)
    await migration.migrate(apply=True)
    late = ObjectId("6acc0dac0cc0a00000000305")
    await stores.todos.insert_one(
        {"_id": late, "user_id": USER, "title": "Sync", "waiting_on": "user", **OLD_FIELDS}
    )
    await stores.conversations.insert_one(
        {"conversation_id": "late-chat", "user_id": USER, "todo_id": str(late)}
    )

    raw = await stores.todos.find_one({"_id": late})
    assert raw is not None
    assert TodoDocument.model_validate({**raw, "id": str(late)}).waiting_on is WaitingOn.TIME

    assert await migration.migrate(apply=True) == 1

    assert await open_todo_questions(USER) == {str(ASKING): QUESTION, str(late): QUESTION}
