"""ConversationRepository on real Postgres: the head's business-key identity, its list rows, and the reads of its entries."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import local_timezone, shown_items

from app.constants.conversation import CONVERSATION_LIST_CHANGED_EVENT
from app.core.websocket_manager import websocket_manager
from app.db.repositories import conversations as conversations_module
from app.db.repositories.connected_app_grants import ConnectedAppGrantsRepository
from app.db.repositories.conversation_entries import ENTRIES
from app.db.repositories.conversation_log import ConversationLogRepository
from app.db.repositories.conversations import ConversationRepository
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.chat_models import ConversationSource, ConversationSyncItem, SystemPurpose
from app.models.connected_app_models import ConnectedAppGrantDocument, ConnectedAppScope
from app.models.conversation_log_models import (
    Entry,
    Notice,
    Reply,
    ReplySettled,
    StopBy,
    StopRequested,
    UserMessage,
)
from app.models.conversation_models import (
    ConversationDescriptionHit,
    ConversationDocument,
    ConversationSearchResults,
    LogPage,
    StoredConversation,
)
from app.services.conversation.log_store import ConversationLogStore
from app.utils.errors import (
    ConversationAlreadyExistsError,
    ConversationIdTakenError,
    ConversationStoreError,
)
from shared.py.conversation_wire import ReplyItem, ReplyOutcome, ToolDataEntry
from shared.py.ids import new_object_id

_SINCE = datetime(2026, 10, 14, 3, 0, tzinfo=UTC)


def _cid() -> str:
    return f"c-{uuid.uuid4().hex}"


def _doc(user_id: str, **overrides: object) -> ConversationDocument:
    data: dict[str, object] = {
        "user_id": user_id,
        "conversation_id": _cid(),
        "description": "New Chat",
        "source": "web",
        "createdAt": datetime.now(UTC),
    }
    data.update(overrides)
    return ConversationDocument.model_validate(data)


def _log(clock: datetime | None = None) -> ConversationLogStore:
    return ConversationLogStore(
        ConversationLogRepository(), (lambda: clock) if clock else (lambda: datetime.now(UTC))
    )


async def _say(doc: ConversationDocument, *entries: Entry) -> None:
    """Append each entry to the conversation's log, as the step and the send route do."""
    for entry in entries:
        await _log().append(doc.conversation_id, doc.user_id, entry)


def _asked(text: str, entry_id: str | None = None) -> UserMessage:
    return UserMessage(
        id=entry_id or f"u-{uuid.uuid4().hex}", text=text, surface=ConversationSource.WEB
    )


def _replied(
    text: str,
    *,
    reply_id: str | None = None,
    cards: tuple[ToolDataEntry, ...] = (),
    follow_ups: tuple[str, ...] = (),
    imported: bool = False,
) -> Reply:
    reply_id = reply_id or f"r-{uuid.uuid4().hex}"
    return Reply(
        id=f"o-{reply_id}",
        reply_id=reply_id,
        attempt_id="a1",
        text=text,
        tool_data=cards,
        follow_up_actions=follow_ups,
        imported=imported,
    )


def _settle(reply_id: str, answers: tuple[str, ...], quote: str | None = None) -> ReplySettled:
    return ReplySettled(
        id=f"settle-{reply_id}",
        reply_id=reply_id,
        outcome=ReplyOutcome.ANSWERED,
        answers=answers,
        through=1,
        quote_target=quote,
    )


async def _execute(engine: AsyncEngine, sql: str, **params: object) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(sql), params)


async def _scalar(engine: AsyncEngine, sql: str, **params: object) -> object:
    async with engine.connect() as connection:
        return (await connection.execute(text(sql), params)).scalar()


async def _entry_count(
    engine: AsyncEngine, *, conversation_id: str | None = None, user_id: str | None = None
) -> object:
    return await _scalar(
        engine,
        "SELECT count(*) FROM conversation_entries"
        " WHERE (CAST(:c AS text) IS NULL OR conversation_id = :c)"
        " AND (CAST(:u AS text) IS NULL OR user_id = :u)",
        c=conversation_id,
        u=user_id,
    )


async def _todo(engine: AsyncEngine, user_id: str) -> str:
    """Insert the todos row a tracked todo's chat names."""
    todo_id = new_object_id()
    await _execute(
        engine,
        "INSERT INTO todos (id, user_id, title) VALUES (:id, :u, 't')",
        id=todo_id,
        u=user_id,
    )
    return todo_id


async def _grant(user_id: str) -> str:
    """Insert the grant of the connected app whose ask opens a chat."""
    grant = await ConnectedAppGrantsRepository().create(
        ConnectedAppGrantDocument(
            user_id=user_id,
            client_id="https://claude.ai/oauth/client-metadata.json",
            scopes=[ConnectedAppScope.READ],
            last_seen_at=datetime.now(UTC),
        )
    )
    return grant.id


async def _workflow(engine: AsyncEngine, user_id: str) -> str:
    """Insert the workflows row a workflow binding names."""
    workflow_id = new_object_id()
    await _execute(
        engine,
        "INSERT INTO workflows (id, user_id, title, trigger_type, delivery, created_at)"
        " VALUES (:id, :u, 'wf', 'manual', 'now', now())",
        id=workflow_id,
        u=user_id,
    )
    return workflow_id


def _seqs(page: LogPage) -> list[int]:
    return [logged.seq for logged in page.entries]


@pytest.fixture
def repo(pg_engine: AsyncEngine) -> ConversationRepository:
    return ConversationRepository()


@pytest.fixture
async def owner(make_user: MakeUser) -> str:
    return await make_user(new_object_id())


@pytest.fixture
async def other(make_user: MakeUser) -> str:
    return await make_user(new_object_id())


# ---- the head ----


async def test_create_then_get_roundtrips_by_business_key(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner, description="hello")

    created = await repo.create(doc)
    fetched = await repo.get(doc.conversation_id, user_id=owner)

    assert created.conversation_id == doc.conversation_id
    assert fetched is not None
    assert (fetched.conversation_id, fetched.description, fetched.createdAt) == (
        doc.conversation_id,
        "hello",
        doc.createdAt,
    )


async def test_a_created_head_starts_an_empty_log_and_stores_no_old_messages(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    doc = _doc(owner, messages=[{"type": "user", "response": "hi"}])

    await repo.create(doc)

    head = await _scalar(
        pg_engine,
        "SELECT (log_head, state IS NULL) FROM conversations WHERE conversation_id = :c",
        c=doc.conversation_id,
    )
    assert head == (0, True)
    assert await _entry_count(pg_engine, conversation_id=doc.conversation_id) == 0


@pytest.mark.parametrize("owed", [True, False])
async def test_create_stores_whether_an_artifact_seed_is_owed(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine, owed: bool
) -> None:
    doc = _doc(owner, artifacts_unseeded=owed)

    await repo.create(doc)

    stored = await _scalar(
        pg_engine,
        "SELECT artifacts_unseeded FROM conversations WHERE conversation_id = :c",
        c=doc.conversation_id,
    )
    assert stored is owed


async def test_get_missing_returns_none(repo: ConversationRepository, owner: str) -> None:
    assert await repo.get(_cid(), user_id=owner) is None


async def test_another_user_can_neither_read_star_nor_delete_the_conversation(
    repo: ConversationRepository, owner: str, other: str
) -> None:
    doc = _doc(owner, description="secret")
    await repo.create(doc)

    assert await repo.get(doc.conversation_id, user_id=other) is None
    assert await repo.set_starred(doc.conversation_id, user_id=other, starred=True) is False
    assert await repo.delete(doc.conversation_id, user_id=other) is False
    still = await repo.get(doc.conversation_id, user_id=owner)
    assert still is not None and still.starred is False


async def test_exists_only_for_the_owner_of_an_existing_conversation(
    repo: ConversationRepository, owner: str, other: str
) -> None:
    doc = _doc(owner)
    await repo.create(doc)

    assert await repo.exists(doc.conversation_id, user_id=owner) is True
    assert await repo.exists(doc.conversation_id, user_id=other) is False
    assert await repo.exists(_cid(), user_id=owner) is False


@pytest.mark.parametrize(
    "kind",
    [
        {"source": ConversationSource.WEB},
        {"source": ConversationSource.WEB, "starred": True},
        {"source": ConversationSource.BACKGROUND},
    ],
)
async def test_a_chat_the_user_started_means_they_have_used_gaia(
    repo: ConversationRepository, owner: str, other: str, kind: dict[str, object]
) -> None:
    assert await repo.has_used_gaia(owner) is False
    await repo.create(_doc(owner, **kind))
    assert await repo.has_used_gaia(owner) is True
    assert await repo.has_used_gaia(other) is False


@pytest.mark.parametrize("purpose", list(SystemPurpose))
async def test_a_thread_gaia_opened_itself_does_not_mean_they_have_used_it(
    repo: ConversationRepository, owner: str, purpose: SystemPurpose
) -> None:
    """Counting one would skip onboarding for every new account it is ever written to."""
    doc = _doc(owner, system_purpose=purpose, source=ConversationSource.WORKFLOW_SYSTEM)
    await repo.create(doc)
    await _say(doc, _asked("run this workflow"))
    assert await repo.has_used_gaia(owner) is False


async def test_a_linked_chat_app_counts_once_they_write_there_themselves(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner, source=ConversationSource.TELEGRAM)
    await repo.create(doc)
    await _say(
        doc,
        UserMessage(
            id="opener", text="Hi GAIA", surface=ConversationSource.TELEGRAM, first_contact=True
        ),
        Notice(id="greeting", text="Hey, it's GAIA.", origin="first_contact"),
    )
    assert await repo.has_used_gaia(owner) is False
    await _say(doc, UserMessage(id="u1", text="book it", surface=ConversationSource.TELEGRAM))
    assert await repo.has_used_gaia(owner) is True


async def test_words_in_a_thread_gaia_opened_do_not_count_for_a_linked_chat_app(
    repo: ConversationRepository, owner: str
) -> None:
    await repo.create(_doc(owner, source=ConversationSource.TELEGRAM))
    thread = _doc(
        owner, system_purpose=next(iter(SystemPurpose)), source=ConversationSource.WORKFLOW_SYSTEM
    )
    await repo.create(thread)
    await _say(thread, _asked("run this workflow"))
    assert await repo.has_used_gaia(owner) is False


async def test_owner_ids_names_the_one_holder_of_an_id(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner)
    await repo.create(doc)

    assert await repo.owner_ids(doc.conversation_id) == {owner}
    assert await repo.owner_ids(_cid()) == set()


async def test_owners_of_maps_each_existing_conversation_to_its_owner(
    repo: ConversationRepository, owner: str, other: str
) -> None:
    mine, theirs = _doc(owner), _doc(other)
    for doc in (mine, theirs, _doc(owner)):
        await repo.create(doc)

    owners = await repo.owners_of([mine.conversation_id, theirs.conversation_id, _cid()])

    assert owners == {mine.conversation_id: owner, theirs.conversation_id: other}


async def test_a_second_create_of_an_id_says_whose_it_is(
    repo: ConversationRepository, owner: str, other: str
) -> None:
    doc = _doc(owner)
    await repo.create(doc)

    with pytest.raises(ConversationAlreadyExistsError) as mine:
        await repo.create(doc.model_copy())
    with pytest.raises(ConversationIdTakenError) as taken:
        await repo.create(doc.model_copy(update={"user_id": other}))

    assert (mine.value.message, mine.value.meta) == (
        f"conversation {doc.conversation_id} already exists",
        {"conversation_id": doc.conversation_id},
    )
    assert (taken.value.message, taken.value.meta) == (
        f"conversation id {doc.conversation_id} belongs to another user",
        {"conversation_id": doc.conversation_id},
    )


async def test_delete_then_gone(repo: ConversationRepository, owner: str) -> None:
    doc = _doc(owner)
    await repo.create(doc)

    assert await repo.delete(doc.conversation_id, user_id=owner) is True
    assert await repo.get(doc.conversation_id, user_id=owner) is None


async def test_a_conversation_recreated_under_a_deleted_ones_id_starts_empty(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    await _say(doc, _asked("deleted secret", "old-0"), _replied("deleted secret", reply_id="old-1"))
    assert await repo.delete(doc.conversation_id, user_id=owner)

    await repo.create(doc)

    assert await _entry_count(pg_engine, conversation_id=doc.conversation_id) == 0
    assert (await repo.search(owner, pattern="secret")).messages == []
    assert await repo.find_owner_of_message(owner, "old-1") is None


# ---- list-row writes ----


async def test_starring_moves_the_activity_time_forward_in_utc(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner, updatedAt=datetime(2020, 1, 1, tzinfo=UTC))
    await repo.create(doc)

    assert await repo.set_starred(doc.conversation_id, user_id=owner, starred=True)

    fetched = await repo.get(doc.conversation_id, user_id=owner)
    assert fetched is not None and fetched.starred is True
    assert fetched.updatedAt is not None and fetched.updatedAt.year > 2020
    assert fetched.updatedAt.utcoffset() == timedelta(0)


async def test_set_description_and_unread(repo: ConversationRepository, owner: str) -> None:
    doc = _doc(owner)
    await repo.create(doc)

    assert await repo.set_description(doc.conversation_id, user_id=owner, description="renamed")
    assert await repo.mark_unread(doc.conversation_id, user_id=owner)

    fetched = await repo.get(doc.conversation_id, user_id=owner)
    assert fetched is not None
    assert (fetched.description, fetched.is_unread) == ("renamed", True)


async def test_reading_says_whether_there_was_something_to_read(
    repo: ConversationRepository, owner: str
) -> None:
    doc, other = _doc(owner), _doc(owner)
    for each in (doc, other):
        await repo.create(each)
        await repo.mark_unread(each.conversation_id, user_id=owner)

    assert await repo.mark_read(doc.conversation_id, user_id=owner) is True
    assert await repo.mark_read(doc.conversation_id, user_id=owner) is False
    assert await repo.mark_read(_cid(), user_id=owner) is False

    read, left = [await repo.get(each.conversation_id, user_id=owner) for each in (doc, other)]
    assert read is not None and left is not None
    assert (read.is_unread, left.is_unread) == (False, True)


async def test_the_phone_rings_only_for_an_unread_chat_of_the_apps_own(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    titles: dict[str, str | None] = {}
    for label, given in {
        "web": {"source": ConversationSource.WEB},
        "phone": {"source": ConversationSource.MOBILE},
        "chat app": {"source": ConversationSource.TELEGRAM},
        "background": {"source": ConversationSource.BACKGROUND},
        "system": {"system_purpose": SystemPurpose.FROM_GAIA},
        "todo": {"todo_id": await _todo(pg_engine, owner)},
        "read": {"is_unread": False},
    }.items():
        doc = _doc(owner, **{"description": label, "is_unread": True, **given})
        await repo.create(doc)
        titles[label] = await repo.unread_chat_title(doc.conversation_id, user_id=owner)

    assert titles == {
        **dict.fromkeys(("chat app", "background", "system", "todo", "read")),
        "web": "web",
        "phone": "phone",
    }


async def test_the_app_icon_counts_the_unread_chats_the_list_shows(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    for given in (
        {"source": ConversationSource.WEB},
        # Two, so counting the unstarred one below in their place would show.
        {"source": ConversationSource.BACKGROUND, "starred": True},
        {"source": ConversationSource.BACKGROUND, "starred": True},
        {"source": ConversationSource.WORKFLOW_SYSTEM, "system_purpose": SystemPurpose.BRIEFING},
        # Not in the list, or read.
        {"source": ConversationSource.TELEGRAM},
        {"source": ConversationSource.BACKGROUND},
        {"todo_id": await _todo(pg_engine, owner)},
        {"is_unread": False},
    ):
        await repo.create(_doc(owner, **{"is_unread": True, **given}))

    assert await repo.count_unread(owner) == 4
    assert await repo.count_unread(new_object_id()) == 0


async def test_a_field_write_to_a_missing_conversation_is_false(
    repo: ConversationRepository, owner: str
) -> None:
    assert await repo.set_starred(_cid(), user_id=owner, starred=True) is False


# ---- the conversation list ----


async def test_the_active_list_leaves_out_starred_and_bot_chats(
    repo: ConversationRepository, owner: str
) -> None:
    web = _doc(owner, source=ConversationSource.WEB)
    bot = _doc(owner, source=ConversationSource.TELEGRAM)
    starred = _doc(owner, source=ConversationSource.WEB, starred=True)
    for doc in (web, bot, starred):
        await repo.create(doc)

    active = await repo.list_active_summaries(owner, skip=0, limit=10)

    assert [(s.conversation_id, s.user_id) for s in active] == [(web.conversation_id, owner)]
    assert await repo.count_active(owner) == 1
    assert [s.conversation_id for s in await repo.list_starred_summaries(owner)] == [
        starred.conversation_id
    ]


async def test_the_active_list_pages_by_skip_and_limit(
    repo: ConversationRepository, owner: str, scans_in_heap_order: None
) -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    docs = {
        label: _doc(owner, createdAt=base + timedelta(hours=hours))
        for label, hours in (("mid", 1), ("new", 2), ("old", 0))
    }
    for doc in docs.values():
        await repo.create(doc)

    second = await repo.list_active_summaries(owner, skip=1, limit=1)
    last_two = await repo.list_active_summaries(owner, skip=1, limit=10)

    assert [s.conversation_id for s in second] == [docs["mid"].conversation_id]
    assert [s.conversation_id for s in last_two] == [
        docs["mid"].conversation_id,
        docs["old"].conversation_id,
    ]
    assert await repo.count_active(owner) == 3


async def test_a_summary_carries_the_list_row_the_sidebar_shows(
    repo: ConversationRepository, owner: str
) -> None:
    created = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
    shown = _doc(
        owner,
        description="Trip plan",
        source=ConversationSource.DESKTOP,
        createdAt=created,
    )
    pinned = _doc(owner, description="Pinned", starred=True, source=ConversationSource.MOBILE)
    for doc in (shown, pinned):
        await repo.create(doc)
    await repo.mark_unread(shown.conversation_id, user_id=owner)

    (active,) = await repo.list_active_summaries(owner, skip=0, limit=10)
    (starred,) = await repo.list_starred_summaries(owner)

    assert (active.description, active.starred, active.is_unread, active.source) == (
        "Trip plan",
        False,
        True,
        ConversationSource.DESKTOP,
    )
    assert active.createdAt == created
    assert active.updatedAt is not None and active.updatedAt > created
    assert (starred.description, starred.starred, starred.is_unread, starred.source) == (
        "Pinned",
        True,
        False,
        ConversationSource.MOBILE,
    )


async def test_both_summary_lists_are_newest_first(
    repo: ConversationRepository, owner: str, scans_in_heap_order: None
) -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    ids: dict[str, str] = {}
    for label, hours in (("old", 0), ("mid", 1), ("new", 2)):
        for kind, starred in (("active", False), ("starred", True)):
            doc = _doc(owner, starred=starred, createdAt=base + timedelta(hours=hours))
            await repo.create(doc)
            ids[f"{label}-{kind}"] = doc.conversation_id

    active = await repo.list_active_summaries(owner, skip=0, limit=10)
    starred_list = await repo.list_starred_summaries(owner)

    assert [s.conversation_id for s in active] == [
        ids["new-active"],
        ids["mid-active"],
        ids["old-active"],
    ]
    assert [s.conversation_id for s in starred_list] == [
        ids["new-starred"],
        ids["mid-starred"],
        ids["old-starred"],
    ]


async def test_recent_conversations_are_the_newest_limit_with_their_entries(
    repo: ConversationRepository, owner: str
) -> None:
    await repo.create(_doc(owner, createdAt=datetime(2026, 1, 1, tzinfo=UTC)))
    middle = _doc(owner, createdAt=datetime(2026, 1, 2, tzinfo=UTC))
    newest = _doc(owner, createdAt=datetime(2026, 1, 3, tzinfo=UTC))
    for doc in (middle, newest):
        await repo.create(doc)
    await _say(newest, _asked("hi", "m1"))

    recent = await repo.recent_for_user(owner, limit=2)

    assert [doc.conversation_id for doc in recent] == [
        newest.conversation_id,
        middle.conversation_id,
    ]
    assert [logged.entry.id for logged in recent[0].entries] == ["m1"]


async def test_find_updated_since_takes_what_changed_after_each_cutoff_and_what_has_no_time(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    past = datetime.now(UTC) - timedelta(hours=1)
    future = datetime.now(UTC) + timedelta(hours=1)
    recent, seen, never = _doc(owner), _doc(owner), _doc(owner)
    for doc in (recent, seen, never):
        await repo.create(doc)
    await _execute(
        pg_engine,
        "UPDATE conversations SET activity_at = NULL WHERE conversation_id = :c",
        c=never.conversation_id,
    )

    found = await repo.find_updated_since(
        owner,
        [
            ConversationSyncItem(conversation_id=recent.conversation_id, last_updated=past),
            ConversationSyncItem(conversation_id=seen.conversation_id, last_updated=future),
            ConversationSyncItem(conversation_id=never.conversation_id, last_updated=future),
        ],
    )

    assert {doc.conversation_id for doc in found} == {
        recent.conversation_id,
        never.conversation_id,
    }


async def test_find_updated_since_leaves_out_a_conversation_last_changed_at_the_cutoff_itself(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    at = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    await _execute(
        pg_engine,
        "UPDATE conversations SET activity_at = :at WHERE conversation_id = :c",
        at=at,
        c=doc.conversation_id,
    )
    item = ConversationSyncItem(conversation_id=doc.conversation_id, last_updated=at)

    assert await repo.find_updated_since(owner, [item]) == []


async def test_all_conversation_ids_lists_every_users_conversations(
    repo: ConversationRepository, owner: str, other: str
) -> None:
    mine, theirs = _doc(owner), _doc(other)
    for doc in (mine, theirs):
        await repo.create(doc)

    assert sorted(await repo.all_conversation_ids()) == sorted(
        [mine.conversation_id, theirs.conversation_id]
    )


# ---- deletes ----


async def test_deleting_conversations_deletes_their_entries(
    repo: ConversationRepository, make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    first, second, third = [await make_user(new_object_id()) for _ in range(3)]
    todo_id = await _todo(pg_engine, third)

    async def seeded(user_id: str, **fields: object) -> str:
        doc = _doc(user_id, **fields)
        await repo.create(doc)
        await _say(doc, _asked("m", f"m-{doc.conversation_id}"))
        return doc.conversation_id

    one = await seeded(first)
    await seeded(first, is_onboarding_demo=True)
    await seeded(second)
    await seeded(third)
    await seeded(third, todo_id=todo_id)
    assert await _entry_count(pg_engine) == 5

    assert await repo.delete(one, user_id=first)
    assert await repo.delete_onboarding_demos(first) == 1
    assert await _entry_count(pg_engine, user_id=first) == 0
    await repo.delete_all_for_user(second)
    assert await _entry_count(pg_engine, user_id=second) == 0
    await repo.delete_all_chats_for_user(third)
    assert await _entry_count(pg_engine, user_id=third) == 1
    await repo.delete_for_todos(third, [todo_id])
    assert await _entry_count(pg_engine) == 0


async def test_delete_all_for_user_returns_ids(repo: ConversationRepository, owner: str) -> None:
    a, b = _doc(owner), _doc(owner)
    for doc in (a, b):
        await repo.create(doc)

    assert set(await repo.delete_all_for_user(owner)) == {a.conversation_id, b.conversation_id}
    assert await repo.count_active(owner) == 0


async def test_delete_onboarding_demos_keeps_every_other_chat(
    repo: ConversationRepository, owner: str
) -> None:
    demo, keep = _doc(owner, is_onboarding_demo=True), _doc(owner)
    for doc in (demo, keep):
        await repo.create(doc)

    assert await repo.delete_onboarding_demos(owner) == 1
    assert await repo.get(keep.conversation_id, user_id=owner) is not None
    assert await repo.get(demo.conversation_id, user_id=owner) is None


# ---- messages read across a conversation ----


async def test_recent_follow_up_actions_reads_only_gaias_newest_window_deduped(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    await _say(
        doc,
        # imported, as the entries migration wrote them: two replies need no settle between
        _replied("old", follow_ups=("outside window",), imported=True),
        _replied("a", follow_ups=("Draft", "Plan"), imported=True),
        _asked("q"),
        Notice(
            id=f"n-{uuid.uuid4().hex}",
            text="b",
            origin="test",
            follow_up_actions=("Plan", "Send"),
        ),
    )

    assert await repo.get_recent_follow_up_actions(owner, doc.conversation_id, window=2) == [
        "Draft",
        "Plan",
        "Send",
    ]


async def test_recent_follow_up_actions_is_scoped_to_the_owner(
    repo: ConversationRepository, owner: str, other: str
) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    await _say(doc, _replied("a", follow_ups=("Draft",)))

    assert await repo.get_recent_follow_up_actions(other, doc.conversation_id, window=5) == []
    assert await repo.get_recent_follow_up_actions(owner, _cid(), window=5) == []


async def test_a_pinned_reply_is_listed_as_the_item_its_chat_shows(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    replied = _replied("pin me")
    await _say(doc, _asked("hi"), replied)

    assert await ConversationLogRepository().set_pinned(
        doc.conversation_id, user_id=owner, message_id=replied.reply_id, pinned=True
    )

    fetched = await repo.get(doc.conversation_id, user_id=owner)
    assert fetched is not None
    [one] = [
        item for item in shown_items(doc.conversation_id, fetched) if item.id == replied.reply_id
    ]
    assert isinstance(one, ReplyItem) and one.pinned is True
    pinned = await repo.list_pinned_messages(owner)
    assert [(hit.conversation_id, hit.item) for hit in pinned] == [(doc.conversation_id, one)]


async def test_an_unpinned_reply_leaves_the_pinned_list(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    await _say(doc, _replied("weekly plan", reply_id="b1"))
    log_repository = ConversationLogRepository()
    assert await log_repository.set_pinned(
        doc.conversation_id, user_id=owner, message_id="b1", pinned=True
    )
    assert [hit.item.id for hit in await repo.list_pinned_messages(owner)] == ["b1"]

    assert await log_repository.set_pinned(
        doc.conversation_id, user_id=owner, message_id="b1", pinned=False
    )

    assert await repo.list_pinned_messages(owner) == []


async def test_a_reload_keeps_every_key_emitters_stamp_on_a_cards_entry(
    repo: ConversationRepository, owner: str
) -> None:
    """tool_category/mcp_ui/mcp_server_url/subagent_id are invisible live but break a reload when dropped."""
    doc = _doc(owner)
    await repo.create(doc)
    card: ToolDataEntry = {
        "tool_name": "tool_calls_data",
        "data": {"tool_name": "gmail_send", "tool_call_id": "tc-1"},
        "timestamp": "2026-01-01",
        "tool_category": "gmail",
        "subagent_id": "sa-1",
        "mcp_ui": {"resource_uri": "ui://card"},
        "mcp_server_url": "https://mcp.example.com",
    }
    replied = _replied("r", cards=(card,))
    await _say(doc, _asked("send it"), replied)

    fetched = await repo.get(doc.conversation_id, user_id=owner)

    assert fetched is not None
    [stored] = [
        item for item in shown_items(doc.conversation_id, fetched) if item.id == replied.reply_id
    ]
    assert isinstance(stored, ReplyItem)
    entry = stored.tool_data[0]
    assert (
        entry.get("tool_category"),
        entry.get("subagent_id"),
        entry.get("mcp_ui"),
        entry.get("mcp_server_url"),
    ) == ("gmail", "sa-1", {"resource_uri": "ui://card"}, "https://mcp.example.com")


async def test_cross_conversation_reads_span_every_chat_and_skip_generated_messages(
    repo: ConversationRepository, owner: str
) -> None:
    first, second = _doc(owner), _doc(owner)
    workflow = _doc(owner, system_purpose=SystemPurpose.WORKFLOW_EXECUTION)
    for doc in (first, second, workflow):
        await repo.create(doc)
    await _say(first, _replied("weekly plan", reply_id="b1"))
    await _say(workflow, _asked("weekly prompt", "w1"))
    assert await repo.has_sent_message(owner) is False

    await _say(second, _asked("hello", "u1"), _replied("weekly recap", reply_id="b2"))
    for doc, reply_id in ((first, "b1"), (second, "b2")):
        await ConversationLogRepository().set_pinned(
            doc.conversation_id, user_id=owner, message_id=reply_id, pinned=True
        )

    assert await repo.has_sent_message(owner) is True
    assert await repo.find_owner_of_message(owner, "b2") == second.conversation_id
    pins = await repo.list_pinned_messages(owner)
    assert {(hit.conversation_id, hit.item.id) for hit in pins} == {
        (first.conversation_id, "b1"),
        (second.conversation_id, "b2"),
    }
    found = await repo.search(owner, pattern="weekly")
    assert {(hit.conversation_id, hit.item.id) for hit in found.messages} == {
        (first.conversation_id, "b1"),
        (second.conversation_id, "b2"),
        (workflow.conversation_id, "w1"),
    }


async def test_has_sent_message_reads_one_entry_however_many_were_sent(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    await _say(doc, _asked("a", "u1"), _asked("b", "u2"))
    issued: list[tuple[str, Sequence[object]]] = []

    def record(
        _conn: object,
        _cursor: object,
        statement: str,
        parameters: Sequence[object],
        _context: object,
        _executemany: bool,
    ) -> None:
        issued.append((statement, parameters))

    event.listen(pg_engine.sync_engine, "before_cursor_execute", record)
    try:
        assert await repo.has_sent_message(owner) is True
    finally:
        event.remove(pg_engine.sync_engine, "before_cursor_execute", record)

    (reads,) = [params for sql, params in issued if "FROM conversation_entries" in sql]
    assert reads[-1] == 1


async def test_a_bounded_cross_conversation_read_takes_at_most_its_limit(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    await _say(doc, _asked("a", "u1"), _asked("b", "u2"))

    assert len(await repo._find_entries(owner, ENTRIES.text.in_(["a", "b"]))) == 2
    assert len(await repo._find_entries(owner, ENTRIES.text.in_(["a", "b"]), limit=1)) == 1


async def test_search_returns_the_newest_matches_up_to_its_limit(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    await _say(doc, _asked("note one", "u1"), _asked("note two", "u2"), _asked("note three", "u3"))

    found = await repo.search(owner, pattern="note", limit=2)

    assert [hit.item.id for hit in found.messages] == ["u3", "u2"]


async def test_search_finds_messages_and_descriptions(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner, description="grocery list")
    await repo.create(doc)
    replied = _replied("the weather is sunny")
    await _say(doc, _asked("go"), replied)
    fetched = await repo.get(doc.conversation_id, user_id=owner)
    assert fetched is not None
    [shown] = [
        item for item in shown_items(doc.conversation_id, fetched) if item.id == replied.reply_id
    ]

    by_message = await repo.search(owner, pattern="weather")
    by_description = await repo.search(owner, pattern="grocery")

    assert [(hit.conversation_id, hit.item) for hit in by_message.messages] == [
        (doc.conversation_id, shown)
    ]
    assert [hit.conversation_id for hit in by_description.conversations] == [doc.conversation_id]


async def test_a_hit_shows_the_message_its_settle_quotes(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    await _say(
        doc,
        _asked("the question", "m1"),
        _replied("needle", reply_id="r1"),
        _settle("r1", ("m1",), quote="m1"),
    )

    [hit] = (await repo.search(owner, pattern="needle")).messages

    assert isinstance(hit.item, ReplyItem) and hit.item.quote is not None
    assert (hit.item.quote.id, hit.item.quote.content) == ("m1", "the question")


async def test_an_entry_without_a_commit_time_is_refused_by_the_table(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    doc = _doc(owner)
    await repo.create(doc)

    with pytest.raises(
        IntegrityError, match='null value in column "at" of relation "conversation_entries"'
    ):
        await _execute(
            pg_engine,
            "INSERT INTO conversation_entries (id, conversation_id, user_id, seq, entry_id, kind,"
            " pinned) VALUES (:id, :c, :u, 1, 'm1', 'user_message', true)",
            id=new_object_id(),
            c=doc.conversation_id,
            u=owner,
        )


async def test_an_entry_whose_body_this_build_cannot_read_is_refused_as_corrupt(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    await _execute(
        pg_engine,
        "INSERT INTO conversation_entries (id, conversation_id, user_id, seq, entry_id, kind,"
        " pinned, at, body) VALUES (:id, :c, :u, 1, 'm1', 'user_message', true, now(),"
        " '{\"not_a_field\": 1}')",
        id=new_object_id(),
        c=doc.conversation_id,
        u=owner,
    )

    with pytest.raises(ConversationStoreError) as corrupt:
        await repo.list_pinned_messages(owner)

    assert (
        corrupt.value.message == "a stored conversation entry is not a log entry this build reads"
    )
    assert corrupt.value.meta == {"seq": "1", "kind": "user_message"}


# ---- pages of a conversation ----


async def test_whole_conversation_reads_return_only_the_newest_page(
    repo: ConversationRepository, owner: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conversations_module, "CONVERSATION_READ_LIMIT", 3)
    doc, other = _doc(owner), _doc(owner)
    for created in (doc, other):
        await repo.create(created)
    await _say(doc, *(_asked("m", f"m{n}") for n in range(1, 6)))
    await _say(other, _asked("o", "o1"))

    fetched = await repo.get(doc.conversation_id, user_id=owner)
    synced = await repo.find_updated_since(
        owner,
        [
            ConversationSyncItem(conversation_id=doc.conversation_id, last_updated=None),
            ConversationSyncItem(conversation_id=other.conversation_id, last_updated=None),
        ],
    )

    assert fetched is not None
    assert [logged.entry.id for logged in fetched.entries] == ["m3", "m4", "m5"]
    assert (fetched.state.head, fetched.has_older, fetched.cursor) == (5, True, 3)
    assert {d.conversation_id: [logged.entry.id for logged in d.entries] for d in synced} == {
        doc.conversation_id: ["m3", "m4", "m5"],
        other.conversation_id: ["o1"],
    }


async def test_a_read_says_whether_older_entries_exist_beyond_its_page(
    repo: ConversationRepository, owner: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conversations_module, "CONVERSATION_READ_LIMIT", 3)
    doc = _doc(owner)
    await repo.create(doc)
    await _say(doc, *(_asked("m", f"m{n}") for n in range(1, 4)))

    exactly = await repo.get(doc.conversation_id, user_id=owner)
    assert exactly is not None
    assert (_seqs(exactly), exactly.has_older, exactly.cursor) == ([1, 2, 3], False, None)

    await _say(doc, _asked("m", "m4"))
    over = await repo.get(doc.conversation_id, user_id=owner)
    (synced,) = await repo.find_updated_since(
        owner, [ConversationSyncItem(conversation_id=doc.conversation_id, last_updated=None)]
    )
    assert over is not None
    assert (_seqs(over), over.has_older, over.cursor) == ([2, 3, 4], True, 2)
    assert (synced.has_older, synced.cursor) == (True, 2)


async def test_entries_before_a_seq_page_back_to_the_first(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    await _say(doc, *(_asked("m", f"m{n}") for n in range(1, 6)))
    cid = doc.conversation_id

    page = await repo.read_entries_before(cid, user_id=owner, before_seq=5, limit=2)
    last = await repo.read_entries_before(cid, user_id=owner, before_seq=3, limit=2)
    exact = await repo.read_entries_before(cid, user_id=owner, before_seq=3, limit=3)

    assert page is not None and last is not None and exact is not None
    assert (_seqs(page), page.has_older, page.cursor, page.state.head) == ([3, 4], True, 3, 5)
    assert (_seqs(last), last.has_older, last.cursor) == ([1, 2], False, None)
    assert (_seqs(exact), exact.has_older) == ([1, 2], False)
    assert await repo.read_entries_before(_cid(), user_id=owner, before_seq=3, limit=2) is None


async def test_a_page_never_splits_a_reply_from_the_settle_that_completes_it(
    repo: ConversationRepository, owner: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conversations_module, "CONVERSATION_READ_LIMIT", 2)
    doc = _doc(owner)
    await repo.create(doc)
    await _say(
        doc,
        _asked("m", "m1"),
        _replied("on it", reply_id="r1"),
        _asked("m", "m2"),
        _asked("m", "m3"),
        _settle("r1", ("m1",)),
    )
    cid = doc.conversation_id

    fetched = await repo.get(cid, user_id=owner)
    older = await repo.read_entries_before(cid, user_id=owner, before_seq=6, limit=2)
    rest = await repo.read_entries_before(cid, user_id=owner, before_seq=2, limit=2)

    assert fetched is not None and older is not None and rest is not None
    assert (_seqs(fetched), fetched.has_older, fetched.cursor) == ([2, 3, 4, 5], True, 2)
    assert _seqs(older) == [2, 3, 4, 5]
    assert (_seqs(rest), rest.has_older) == ([1], False)


# ---- tracked todo chats ----


async def test_a_todos_chat_is_never_listed_starred_counted_or_searched(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    todos = [await _todo(pg_engine, owner) for _ in range(3)]
    chat = _doc(owner, source=ConversationSource.WEB, description="normal")
    todo_chat = _doc(owner, todo_id=todos[0], description="Watch the deploy")
    # Starring or an approval card must not pull it into the sidebar either.
    starred_todo_chat = _doc(owner, todo_id=todos[1], starred=True)
    approval_todo_chat = _doc(owner, todo_id=todos[2], source=ConversationSource.BACKGROUND)
    for doc in (chat, todo_chat, starred_todo_chat, approval_todo_chat):
        await repo.create(doc)
    await _say(todo_chat, _asked("go"), _replied("the deploy is green"))

    active = await repo.list_active_summaries(owner, skip=0, limit=10)

    assert [s.conversation_id for s in active] == [chat.conversation_id]
    assert await repo.count_active(owner) == 1
    assert await repo.list_starred_summaries(owner) == []
    assert await repo.search(owner, pattern="deploy") == ConversationSearchResults()


async def test_search_skips_a_todos_chat_but_finds_a_described_one(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    todo_chat = _doc(owner, todo_id=await _todo(pg_engine, owner), description="needle todo")
    described = _doc(owner, description="needle notes")
    for doc in (todo_chat, described):
        await repo.create(doc)
    await _say(todo_chat, _asked("needle", "t1"))

    found = await repo.search(owner, pattern="needle")
    assert found.messages == []
    assert found.conversations == [
        ConversationDescriptionHit(
            conversation_id=described.conversation_id, description="needle notes"
        )
    ]

    await _say(described, _asked("needle", "d1"))
    found = await repo.search(owner, pattern="needle")
    assert [(hit.conversation_id, hit.item.id) for hit in found.messages] == [
        (described.conversation_id, "d1")
    ]


async def test_the_chat_is_found_by_its_todo_and_the_todo_by_its_chat(
    repo: ConversationRepository, owner: str, other: str, pg_engine: AsyncEngine
) -> None:
    todo_id, unbound = await _todo(pg_engine, owner), await _todo(pg_engine, owner)
    todo_chat, chat = _doc(owner, todo_id=todo_id), _doc(owner)
    for doc in (todo_chat, chat):
        await repo.create(doc)

    assert await repo.find_todo_conversation_id(owner, todo_id) == todo_chat.conversation_id
    assert await repo.find_todo_conversation_id(owner, unbound) is None
    assert await repo.find_todo_conversation_id(other, todo_id) is None
    assert await repo.get_todo_id(todo_chat.conversation_id, user_id=owner) == todo_id
    assert await repo.get_todo_id(chat.conversation_id, user_id=owner) is None
    assert await repo.get_todo_id(todo_chat.conversation_id, user_id=other) is None


async def test_a_second_chat_for_the_same_todo_loses_the_create(
    repo: ConversationRepository, owner: str, other: str, pg_engine: AsyncEngine
) -> None:
    todo_id = await _todo(pg_engine, owner)

    assert await repo.try_create(_doc(owner, todo_id=todo_id)) is True
    assert await repo.try_create(_doc(owner, todo_id=todo_id)) is False
    # Unbound chats never collide.
    assert await repo.try_create(_doc(owner)) is True
    assert await repo.try_create(_doc(owner)) is True


async def test_deleting_todos_deletes_only_their_chats(
    repo: ConversationRepository, owner: str, other: str, pg_engine: AsyncEngine
) -> None:
    one, two, three = [await _todo(pg_engine, owner) for _ in range(3)]
    first, second = _doc(owner, todo_id=one), _doc(owner, todo_id=two)
    kept, chat = _doc(owner, todo_id=three), _doc(owner)
    foreign = _doc(other, todo_id=await _todo(pg_engine, other))
    for doc in (first, second, kept, chat, foreign):
        await repo.create(doc)

    deleted = await repo.delete_for_todos(owner, [one, two])

    assert sorted(deleted) == sorted([first.conversation_id, second.conversation_id])
    assert await repo.exists(kept.conversation_id, user_id=owner)
    assert await repo.exists(chat.conversation_id, user_id=owner)
    assert await repo.exists(foreign.conversation_id, user_id=other)
    assert await repo.delete_for_todos(owner, [new_object_id()]) == []


async def test_retitling_todos_retitles_only_their_chats_and_marks_them_for_sync(
    repo: ConversationRepository, owner: str, other: str, pg_engine: AsyncEngine
) -> None:
    one, two = await _todo(pg_engine, owner), await _todo(pg_engine, owner)
    stale = datetime(2020, 1, 1, tzinfo=UTC)
    bound = _doc(owner, todo_id=one, description="Watch staging", updatedAt=stale)
    untouched = [
        _doc(owner, todo_id=two, description="Watch canary"),
        _doc(owner, description="Watch staging"),
    ]
    foreign = _doc(other, todo_id=await _todo(pg_engine, other), description="Watch staging")
    for doc in (bound, *untouched, foreign):
        await repo.create(doc)

    await repo.retitle_todo_chats(owner, [one], "Watch production")

    retitled = await repo.get(bound.conversation_id, user_id=owner)
    assert retitled is not None and retitled.description == "Watch production"
    # A client syncs a chat by updatedAt, so the new title must move it.
    assert retitled.updatedAt is not None and retitled.updatedAt > stale
    for doc in untouched:
        kept = await repo.get(doc.conversation_id, user_id=owner)
        assert kept is not None and kept.description == doc.description
    kept_foreign = await repo.get(foreign.conversation_id, user_id=other)
    assert kept_foreign is not None and kept_foreign.description == "Watch staging"


async def test_retitling_todos_never_touches_a_todo_the_user_does_not_own(
    repo: ConversationRepository, owner: str, other: str, pg_engine: AsyncEngine
) -> None:
    theirs = _doc(other, todo_id=await _todo(pg_engine, other), description="Their chat")
    await repo.create(theirs)

    await repo.retitle_todo_chats(owner, [theirs.todo_id or ""], "Mine now")

    kept = await repo.get(theirs.conversation_id, user_id=other)
    assert kept is not None and kept.description == "Their chat"


async def test_retitling_a_todo_chat_pushes_its_new_title_to_the_owner(
    repo: ConversationRepository,
    owner: str,
    pg_engine: AsyncEngine,
    list_pushes: ListPushes,
) -> None:
    bound = _doc(owner, todo_id=await _todo(pg_engine, owner), description="Old title")
    await repo.create(bound)
    await list_pushes.settle()
    list_pushes.announced.clear()

    await repo.retitle_todo_chats(owner, [bound.todo_id or ""], "New title")
    await list_pushes.settle()

    assert list_pushes.announced == [_list_changed(owner, bound.conversation_id)]


# ---- system conversations ----


async def test_a_conversation_bound_to_a_workflow_is_found_by_it(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    workflow_id = await _workflow(pg_engine, owner)
    doc = _doc(owner, system_purpose=SystemPurpose.WORKFLOW_EXECUTION)
    await repo.create(doc)

    assert await repo.set_workflow_binding(
        doc.conversation_id, user_id=owner, workflow_id=workflow_id
    )

    assert await repo.find_workflow_conversation_id(owner, workflow_id) == doc.conversation_id
    assert (
        await repo.get_source(doc.conversation_id, user_id=owner)
        is ConversationSource.WORKFLOW_SYSTEM
    )
    assert await repo.find_workflow_conversation_id(owner, new_object_id()) is None


async def test_a_users_system_conversation_is_found_by_its_purpose(
    repo: ConversationRepository, owner: str, other: str
) -> None:
    briefings = _doc(owner, system_purpose=SystemPurpose.BRIEFING)
    email = _doc(owner, system_purpose=SystemPurpose.EMAIL_PROCESSING)
    theirs = _doc(other, system_purpose=SystemPurpose.BRIEFING)
    for doc in (briefings, email, theirs, _doc(owner)):
        await repo.create(doc)

    found = await repo.find_system_conversation(owner, SystemPurpose.BRIEFING)

    assert found is not None and found.conversation_id == briefings.conversation_id
    assert await repo.find_system_conversation(new_object_id(), SystemPurpose.BRIEFING) is None


async def test_whether_gaia_made_a_conversation_is_read_off_its_purpose(
    repo: ConversationRepository, owner: str
) -> None:
    holo = _doc(owner, system_purpose=SystemPurpose.HOLO_CARD)
    chat = _doc(owner)
    for doc in (holo, chat):
        await repo.create(doc)

    listed = {
        summary.conversation_id: summary.model_dump()["is_system_generated"]
        for summary in await repo.list_active_summaries(owner, skip=0, limit=10)
    }

    assert await repo.is_system_generated(holo.conversation_id) is True
    assert await repo.is_system_generated(chat.conversation_id) is False
    assert listed == {holo.conversation_id: True, chat.conversation_id: False}


async def test_is_workflow_execution_only_for_a_workflows_own_conversation(
    repo: ConversationRepository, owner: str
) -> None:
    # The workflow thread reset keys on this: an email run is system-generated too.
    workflow = _doc(owner, system_purpose=SystemPurpose.WORKFLOW_EXECUTION)
    email = _doc(owner, system_purpose=SystemPurpose.EMAIL_PROCESSING)
    chat = _doc(owner)
    for doc in (workflow, email, chat):
        await repo.create(doc)

    assert await repo.is_workflow_execution(workflow.conversation_id) is True
    assert await repo.is_workflow_execution(email.conversation_id) is False
    assert await repo.is_workflow_execution(chat.conversation_id) is False
    assert await repo.is_workflow_execution(_cid()) is False


async def test_get_source_of_an_existing_and_a_missing_conversation(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner, source=ConversationSource.WEB)
    await repo.create(doc)

    assert await repo.get_source(doc.conversation_id, user_id=owner) is ConversationSource.WEB
    assert await repo.get_source(_cid(), user_id=owner) is None


# ---- the briefing's bot reply sync ----


def _on(surface: ConversationSource, text: str = "hi") -> UserMessage:
    return UserMessage(id=f"u-{uuid.uuid4().hex}", text=text, surface=surface)


async def _said_at(doc: ConversationDocument, minutes: int, entry: Entry) -> None:
    """Append entry to the conversation's log as committed minutes after the cutoff."""
    await _log(_SINCE + timedelta(minutes=minutes)).append(doc.conversation_id, doc.user_id, entry)


@pytest.fixture
async def bot_replies(repo: ConversationRepository, owner: str, other: str) -> str:
    """Seed the owner's bot and web messages around the cutoff, and another user's."""
    telegram = _doc(owner, source=ConversationSource.TELEGRAM)
    whatsapp = _doc(owner, source=ConversationSource.WHATSAPP)
    web = _doc(owner, source=ConversationSource.WEB)
    someone_else = _doc(other, source=ConversationSource.TELEGRAM)
    for doc in (telegram, whatsapp, web, someone_else):
        await repo.create(doc)
    await _said_at(telegram, 0, _on(ConversationSource.TELEGRAM, "at the cutoff"))
    await _said_at(telegram, 1, _on(ConversationSource.TELEGRAM, "first"))
    await _said_at(whatsapp, 2, _on(ConversationSource.WHATSAPP, "middle"))
    await _said_at(telegram, 3, _on(ConversationSource.TELEGRAM, "latest"))
    await _said_at(telegram, 4, _replied("gaia's reply"))
    await _said_at(web, 5, _on(ConversationSource.WEB))
    await _said_at(someone_else, 5, _on(ConversationSource.TELEGRAM, "someone else"))
    return owner


async def test_bot_replies_are_the_users_platform_messages_after_the_cutoff_newest_first(
    repo: ConversationRepository, bot_replies: str
) -> None:
    rows = await repo.list_bot_replies_since(bot_replies, _SINCE, limit=10)

    assert [(row.source, row.text) for row in rows] == [
        ("telegram", "latest"),
        ("whatsapp", "middle"),
        ("telegram", "first"),
    ]


async def test_a_message_entrys_surface_is_a_column(
    pg_engine: AsyncEngine, bot_replies: str
) -> None:
    async with pg_engine.connect() as connection:
        surfaces = (
            (
                await connection.execute(
                    text(
                        "SELECT surface FROM conversation_entries WHERE kind = 'user_message' ORDER BY surface"
                    )
                )
            )
            .scalars()
            .all()
        )

    assert surfaces == ["telegram"] * 4 + ["web", "whatsapp"]


async def test_the_bot_reply_limit_keeps_the_newest(
    repo: ConversationRepository, bot_replies: str
) -> None:
    rows = await repo.list_bot_replies_since(bot_replies, _SINCE, limit=1)

    assert [row.text for row in rows] == ["latest"]


async def test_a_bot_reply_cutoff_in_another_timezone_is_compared_in_utc(
    repo: ConversationRepository, bot_replies: str
) -> None:
    new_york = timezone(timedelta(hours=-5))

    with local_timezone("Asia/Kolkata"):
        rows = await repo.list_bot_replies_since(bot_replies, _SINCE.astimezone(new_york), limit=10)

    assert len(rows) == 3


# ---- the mutation contracts: scoping, ordering, errors and pushes ----


async def test_the_starred_list_is_the_owners_alone(
    repo: ConversationRepository, owner: str, other: str
) -> None:
    mine, theirs = _doc(owner, starred=True), _doc(other, starred=True)
    for doc in (mine, theirs):
        await repo.create(doc)

    starred = await repo.list_starred_summaries(owner)

    assert [s.conversation_id for s in starred] == [mine.conversation_id]


async def test_a_conversation_bound_to_a_workflow_without_its_purpose_is_not_the_runs_chat(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    workflow_id = await _workflow(pg_engine, owner)
    plain = _doc(owner)
    await repo.create(plain)
    await repo.set_workflow_binding(plain.conversation_id, user_id=owner, workflow_id=workflow_id)

    assert await repo.find_workflow_conversation_id(owner, workflow_id) is None


@unit_of_work
async def _recent_by_a_scan_in_heap_order(
    repo: ConversationRepository, user_id: str, limit: int
) -> list[StoredConversation]:
    """Read recent_for_user with the planner barred from the index that happens to sort by created_at."""
    unit = current_unit()
    for setting in ("enable_indexscan", "enable_bitmapscan", "enable_indexonlyscan"):
        await unit.execute(text(f"SET LOCAL {setting} = off"))
    return await repo.recent_for_user(user_id, limit=limit)


async def test_recent_conversations_are_the_owners_newest_first_whatever_the_plan(
    repo: ConversationRepository, owner: str, other: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conversations_module, "SYNC_PAGE_READ_CONCURRENCY", 1)
    newest, middle, old = (
        _doc(owner, createdAt=datetime(2026, 1, day, tzinfo=UTC)) for day in (3, 2, 1)
    )
    for doc in (old, middle, newest):
        await repo.create(doc)
    await repo.create(_doc(other, createdAt=datetime(2026, 2, 1, tzinfo=UTC)))

    recent = await _recent_by_a_scan_in_heap_order(repo, owner, 2)

    assert [doc.conversation_id for doc in recent] == [
        newest.conversation_id,
        middle.conversation_id,
    ]


async def test_a_conversation_deleted_as_it_was_created_says_so(
    repo: ConversationRepository, owner: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = _doc(owner)
    read = repo.get

    async def get_after_delete(
        conversation_id: str, *, user_id: str
    ) -> ConversationDocument | None:
        await repo.delete(conversation_id, user_id=user_id)
        return await read(conversation_id, user_id=user_id)

    monkeypatch.setattr(repo, "get", get_after_delete)

    with pytest.raises(ConversationAlreadyExistsError) as raised:
        await repo.create(doc)

    assert (raised.value.message, raised.value.meta) == (
        f"conversation {doc.conversation_id} was deleted as it was created",
        {"conversation_id": doc.conversation_id},
    )


async def test_a_second_chat_for_a_todo_says_which_todo_holds_one(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    todo_id = await _todo(pg_engine, owner)
    await repo.create(_doc(owner, todo_id=todo_id))

    with pytest.raises(AlreadyExistsError) as raised:
        await repo.create(_doc(owner, todo_id=todo_id))

    assert str(raised.value) == f"todo {todo_id} already has a conversation"


async def test_search_ignores_case_in_messages_and_descriptions(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner, description="Grocery List")
    await repo.create(doc)
    await _say(doc, _asked("Sunny WEATHER today", "u1"))

    found_by_text = await repo.search(owner, pattern="weather")
    found_by_description = await repo.search(owner, pattern="grocery")

    assert [hit.item.id for hit in found_by_text.messages] == ["u1"]
    assert [hit.conversation_id for hit in found_by_description.conversations] == [
        doc.conversation_id
    ]


async def test_matching_descriptions_are_the_owners_newest_activity_first_up_to_the_limit(
    repo: ConversationRepository, owner: str, other: str
) -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    oldest, middle, newest = (
        _doc(
            owner,
            conversation_id=f"c-{rank}",
            description="plan",
            updatedAt=base + timedelta(days=day),
        )
        for rank, day in ((1, 0), (2, 1), (3, 2))
    )
    await repo.create(_doc(other, description="plan", updatedAt=base + timedelta(days=9)))
    for doc in (oldest, middle, newest):
        await repo.create(doc)

    found = await repo.search(owner, pattern="plan", limit=2)

    assert [hit.conversation_id for hit in found.conversations] == ["c-3", "c-2"]


async def test_descriptions_with_one_activity_time_list_by_conversation_id(
    repo: ConversationRepository, owner: str
) -> None:
    at = datetime(2026, 1, 1, tzinfo=UTC)
    for rank in (3, 2, 1):
        await repo.create(
            _doc(
                owner,
                conversation_id=f"c-{rank}",
                description="plan",
                updatedAt=at,
                createdAt=at + timedelta(days=rank),
            )
        )

    found = await repo.search(owner, pattern="plan")

    assert [hit.conversation_id for hit in found.conversations] == ["c-1", "c-2", "c-3"]


async def test_message_search_reads_only_the_kinds_that_carry_text(
    repo: ConversationRepository, owner: str, pg_engine: AsyncEngine
) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    await _say(doc, _asked("needle", "u1"), StopRequested(id="s1", by=StopBy.USER))
    await _execute(
        pg_engine,
        "UPDATE conversation_entries SET text = 'needle' WHERE entry_id = 's1'",
    )

    found = await repo.search(owner, pattern="needle", limit=1)

    assert [hit.item.id for hit in found.messages] == ["u1"]


@dataclass
class ListPushes:
    """The conversation-list pushes a repository write queued: what was spawned and what was announced."""

    spawned: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    announced: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    tasks: list[asyncio.Task[object]] = field(default_factory=list)

    async def settle(self) -> None:
        await asyncio.gather(*self.tasks)


@pytest.fixture
def list_pushes(monkeypatch: pytest.MonkeyPatch) -> ListPushes:
    pushes = ListPushes()

    async def announce(user_id: str, message: dict[str, object]) -> None:
        pushes.announced.append((user_id, message))

    def spawn(
        operation: str, coro: Coroutine[object, object, object], **context: object
    ) -> asyncio.Task[object]:
        pushes.spawned.append((operation, context))
        pushes.tasks.append(asyncio.ensure_future(coro))
        return pushes.tasks[-1]

    monkeypatch.setattr(websocket_manager, "announce", announce)
    monkeypatch.setattr(conversations_module, "spawn_logged_task", spawn)
    return pushes


def _list_changed(user_id: str, conversation_id: str) -> tuple[str, dict[str, object]]:
    return (user_id, {"type": CONVERSATION_LIST_CHANGED_EVENT, "conversation_id": conversation_id})


async def test_a_list_row_write_pushes_the_conversation_to_its_owner_alone(
    repo: ConversationRepository, owner: str, list_pushes: ListPushes
) -> None:
    doc = _doc(owner)
    await repo.create(doc)

    assert await repo.set_starred(doc.conversation_id, user_id=owner, starred=True)
    await list_pushes.settle()

    assert list_pushes.spawned == [
        ("conversation_list_push", {"conversation_id": doc.conversation_id})
    ]
    assert list_pushes.announced == [_list_changed(owner, doc.conversation_id)]


async def test_a_fresh_conversation_reads_at_log_head_zero(
    repo: ConversationRepository, owner: str
) -> None:
    doc = _doc(owner)
    await repo.create(doc)

    fetched = await repo.get(doc.conversation_id, user_id=owner)

    assert fetched is not None and fetched.state.head == 0


async def test_find_updated_since_never_reads_another_users_conversation(
    repo: ConversationRepository, owner: str, other: str
) -> None:
    mine, theirs = _doc(owner), _doc(other)
    for doc in (mine, theirs):
        await repo.create(doc)
    items = [
        ConversationSyncItem(conversation_id=doc.conversation_id, last_updated=None)
        for doc in (mine, theirs)
    ]

    found = await repo.find_updated_since(owner, items)

    assert [doc.conversation_id for doc in found] == [mine.conversation_id]


async def test_pinned_messages_list_oldest_first(repo: ConversationRepository, owner: str) -> None:
    doc = _doc(owner)
    await repo.create(doc)
    await _say(doc, _asked("first", "u1"), _asked("second", "u2"))
    log_repository = ConversationLogRepository()
    for reply_id in ("u1", "u2"):
        assert await log_repository.set_pinned(
            doc.conversation_id, user_id=owner, message_id=reply_id, pinned=True
        )

    pinned = await repo.list_pinned_messages(owner)

    assert [hit.item.id for hit in pinned] == ["u1", "u2"]


async def test_a_chat_names_the_app_that_opened_it_for_its_owner_only(
    repo: ConversationRepository, owner: str, other: str
) -> None:
    grant_id = await _grant(owner)
    opened = _doc(owner, source=ConversationSource.MCP, connected_app_grant_id=grant_id)
    own = _doc(owner)
    for doc in (opened, own):
        await repo.create(doc)

    assert await repo.connected_app_grant_id(opened.conversation_id, user_id=owner) == grant_id
    assert await repo.connected_app_grant_id(own.conversation_id, user_id=owner) is None
    assert await repo.connected_app_grant_id(opened.conversation_id, user_id=other) is None
    assert await repo.connected_app_grant_id(_cid(), user_id=owner) is None


async def test_a_chat_cannot_name_another_users_grant(
    repo: ConversationRepository, owner: str, other: str
) -> None:
    theirs = await _grant(other)

    with pytest.raises(RepositoryError, match="connected_app_grant_id_user_id_fkey"):
        await repo.create(_doc(owner, source=ConversationSource.MCP, connected_app_grant_id=theirs))


async def test_the_chats_to_read_are_every_kind_of_the_users_own_last_used_first(
    repo: ConversationRepository, owner: str, other: str, pg_engine: AsyncEngine
) -> None:
    now = datetime(2026, 12, 28, 10, tzinfo=UTC)
    for name, user, source, used in (
        ("Trip to Goa", owner, ConversationSource.WHATSAPP, 3),
        ("50% off trip", owner, ConversationSource.WEB, 1),
        ("Budget", owner, ConversationSource.WEB, 2),
        ("Never used", owner, ConversationSource.WEB, None),
        ("Never used, oldest", owner, ConversationSource.WEB, None),
        ("Never used, newest", owner, ConversationSource.WEB, None),
        ("Trip of theirs", other, ConversationSource.WEB, 1),
    ):
        made = now - timedelta(days={"Never used, oldest": 3, "Never used, newest": 1}.get(name, 2))
        doc = _doc(user, description=name, source=source, createdAt=made)
        await repo.create(doc)
        async with pg_engine.begin() as connection:
            await connection.execute(
                text("UPDATE conversations SET activity_at = :at WHERE conversation_id = :id"),
                {"at": now - timedelta(hours=used) if used else None, "id": doc.conversation_id},
            )

    # Postgres reads a table it knows is tiny as it lies, not through an index that is already in order.
    async with pg_engine.begin() as connection:
        await connection.execute(text("ANALYZE conversations"))

    async def listed(
        *, title: str | None = None, source: ConversationSource | None = None, limit: int = 9
    ) -> list[str]:
        chats = await repo.list_for_reading(owner, title=title, source=source, limit=limit)
        return [chat.description for chat in chats]

    assert await listed() == [
        "50% off trip",
        "Budget",
        "Trip to Goa",
        "Never used, newest",
        "Never used",
        "Never used, oldest",
    ]
    assert await listed(limit=2) == ["50% off trip", "Budget"]
    assert await listed(title="TRIP") == ["50% off trip", "Trip to Goa"]
    assert await listed(title="0% o") == ["50% off trip"]
    assert await listed(title="%") == ["50% off trip"]
    assert await listed(source=ConversationSource.WHATSAPP) == ["Trip to Goa"]
