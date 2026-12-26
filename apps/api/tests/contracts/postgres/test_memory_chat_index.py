"""Past chats are searchable because their log is, on real Postgres."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, date, datetime, time
import math
from types import SimpleNamespace
from typing import Any, Protocol, Self
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import ensure_postgres_conversation

from app.constants.chat import ConversationSource
from app.constants.memory import (
    CHAT_INDEX_PAGE,
    MEMORY_WRITE_LOCK_KEY,
    MemoryKind,
    MemoryShelfLife,
    MemorySourceType,
    PassageKind,
)
from app.db.memory_scope import TimeWindow
from app.db.tables.conversations import ConversationRow
from app.db.tables.memory import MemoryChat, MemoryPassage, MemoryRecord
from app.db.vector import memory_chats, memory_vectors
from app.db.vector.memory_chats import (
    Exchange,
    IndexedPassage,
    PassageSearch,
    UnindexedChat,
    _chats_by_words,
    _searched,
)
from app.memory import chat_index, forgetting, ingestion, management, pg_store
from app.memory.forgetting import Forgotten
from app.memory.locks import memory_lock
from app.memory.passages import Passage
from app.memory.pg_store._session import memory_session
from app.memory.schemas import ExtractedFact, ExtractedMemoryBatch
from app.models.conversation_log_models import Reply, ReplySettled, UserMessage
from app.services.conversation.log_store import ConversationLogStore
from app.utils.timezone import Timezone
from shared.py.conversation_wire import ReplyOutcome

USER, OTHER = "507f1f77bcf86cd799439011", "507f1f77bcf86cd799439012"
MODEL = "text-embedding-3-small"
DAY = date(2026, 12, 1)


def _vector(content: str) -> list[float]:
    """Point one way for a passage about the trip, the other for any other, and between for one of several sentences."""
    near = float("trip" in content) / (1 + content.count(". "))
    return [near, 1 - near, *[0.0] * 1534]


async def _embed(texts: list[str]) -> list[list[float]]:
    return [_vector(content) for content in texts]


@pytest.fixture(autouse=True)
def embedder(pg_engine: AsyncEngine) -> Iterator[list[str]]:
    embedded: list[str] = []

    async def embed(texts: list[str]) -> list[list[float]]:
        embedded.extend(texts)
        return await _embed(texts)

    with patch.object(chat_index, "embed_batch", embed):
        yield embedded


class Chat:
    """A conversation written the way the runtime writes one: each entry appended to its log."""

    def __init__(
        self, engine: AsyncEngine, log: ConversationLogStore, name: str, user: str
    ) -> None:
        self.engine, self.log, self.name, self.user, self.said = engine, log, name, user, 0

    async def exchange(self, message: str, reply: str = "ok") -> Self:
        await ensure_postgres_conversation(self.engine, self.name, self.user)
        self.said += 1
        name = f"{self.name}-{self.said}"
        source = ConversationSource.WEB
        for entry in (
            UserMessage(id=f"u-{name}", text=message, surface=source, imported=True),
            Reply(id=f"r-{name}", reply_id=name, attempt_id="a", text=reply, imported=True),
            ReplySettled(
                id=f"s-{name}",
                reply_id=name,
                outcome=ReplyOutcome.ANSWERED,
                answers=(f"u-{name}",),
                through=0,
                quote_target=None,
                imported=True,
            ),
        ):
            await self.log.append(self.name, self.user, entry)
        return self

    async def says(self, message: str | None) -> Self:
        """Append only a message of the user's, with no reply yet; None is one of files alone."""
        await ensure_postgres_conversation(self.engine, self.name, self.user)
        self.said += 1
        name = f"u-{self.name}-{self.said}"
        source = ConversationSource.WEB
        await self.log.append(
            self.name,
            self.user,
            UserMessage(id=name, text=message or "", surface=source, imported=True),
        )
        if message is None:
            async with self.engine.begin() as connection:
                await connection.execute(
                    text("UPDATE conversation_entries SET text = NULL WHERE entry_id = :id"),
                    {"id": name},
                )
        return self

    async def hears(self, reply: str) -> Self:
        """Append only something GAIA says."""
        await ensure_postgres_conversation(self.engine, self.name, self.user)
        self.said += 1
        name = f"r-{self.name}-{self.said}"
        await self.log.append(
            self.name,
            self.user,
            Reply(id=name, reply_id=name, attempt_id="a", text=reply, imported=True),
        )
        return self


class StartChat(Protocol):
    def __call__(self, name: str, user: str = USER) -> Chat: ...


@pytest.fixture
def chat(pg_engine: AsyncEngine, log: ConversationLogStore) -> StartChat:
    def start(name: str, user: str = USER) -> Chat:
        return Chat(pg_engine, log, name, user)

    return start


async def _stored() -> list[tuple[str, str]]:
    async with memory_session() as session:
        rows = await session.execute(
            select(MemoryPassage.conversation_id, MemoryPassage.content).order_by(
                MemoryPassage.conversation_id, MemoryPassage.seq, MemoryPassage.kind.desc()
            )
        )
        return [(name, content) for name, content in rows]


async def _found(words: list[str], n: int = 9, window: TimeWindow = TimeWindow()) -> list[str]:
    chats = await memory_chats.nearest_chats(USER, MODEL, _vector("trip"), words, n, window=window)
    return [name for name, _ in chats]


# ---- built from the log ----


@pytest.mark.regression
async def test_every_chat_becomes_searchable_however_it_was_missed(chat: StartChat) -> None:
    """79% of real web chats on production had no passage: only the turn that wrote one could."""
    await (await chat("a").exchange("which hotel?", "Casa Balthazar")).exchange("thanks", "anytime")
    await chat("b").exchange("hello", "hi")

    assert await chat_index.index_missing_chats() == 6
    assert await _stored() == [
        ("a", "which hotel?"),
        ("a", "user: which hotel?\ngaia: Casa Balthazar"),
        ("a", "thanks"),
        ("a", "user: thanks\ngaia: anytime"),
        ("b", "hello"),
        ("b", "user: hello\ngaia: hi"),
    ]
    assert await chat_index.index_missing_chats() == 0


async def test_a_new_exchange_costs_only_itself_and_the_one_before(
    chat: StartChat, embedder: list[str]
) -> None:
    talk = chat("a")
    for message in ("one", "two"):
        await talk.exchange(message)
    await chat_index.index_chat("a", USER)
    embedder.clear()

    await talk.exchange("three")
    await chat_index.index_chat("a", USER)

    assert [content for content in embedder if not content.startswith("user:")] == ["two", "three"]
    assert len(await _stored()) == 6


@pytest.mark.parametrize(
    "automated",
    [
        {"system_purpose": "workflow_execution"},
        {"source": "background"},
        {"is_onboarding_demo": True},
    ],
)
async def test_what_gaia_says_to_itself_is_not_the_users_chat(
    chat: StartChat, pg_engine: AsyncEngine, automated: dict[str, str | bool]
) -> None:
    await chat("a").exchange("Run the daily workflow")
    async with pg_engine.begin() as connection:
        await connection.execute(update(ConversationRow).values(**automated))

    assert await chat_index.index_missing_chats() == 0
    assert await chat_index.index_chat("a", USER) == 0


async def test_one_failing_chat_is_retried_and_does_not_hold_up_the_rest(chat: StartChat) -> None:
    await chat("a").exchange("breaks")
    await chat("b").exchange("fine")
    working = _embed

    async def flaky(texts: list[str]) -> list[list[float]]:
        if "breaks" in texts:
            raise ConnectionError("embedder down")
        return await working(texts)

    with patch.object(chat_index, "embed_batch", flaky):
        assert await chat_index.index_missing_chats() == 2
    assert {name for name, _ in await _stored()} == {"b"}

    await chat_index.index_missing_chats()
    assert {name for name, _ in await _stored()} == {"a", "b"}


async def test_the_catch_up_reads_page_after_page_and_one_user_when_asked(chat: StartChat) -> None:
    for name in ("a", "b", "c"):
        await chat(name).exchange("hello")
    await chat("theirs", OTHER).exchange("hello")

    with patch.object(chat_index, "CHAT_INDEX_PAGE", 1):
        assert await chat_index.index_missing_chats(USER) == 6

    assert {name for name, _ in await _stored()} == {"a", "b", "c"}


async def test_several_chats_are_indexed_at_once_and_no_more_than_allowed(chat: StartChat) -> None:
    for name in ("a", "b", "c", "d", "e"):
        await chat(name).exchange("hello")
    running, most = 0, 0
    index = chat_index._index

    # Counted on the way in, before any I/O: every chat let through at once is in by then.
    async def counted(unindexed: UnindexedChat) -> int:
        nonlocal running, most
        running += 1
        most = max(most, running)
        try:
            return await index(unindexed)
        finally:
            running -= 1

    with (
        patch.object(chat_index, "embed_batch", _embed),
        patch.object(chat_index, "_index", counted),
        patch.object(chat_index, "CHAT_INDEX_CONCURRENCY", 2),
    ):
        assert await chat_index.index_missing_chats() == 10

    assert most == 2


async def test_what_is_said_while_a_chat_is_read_waits_for_the_next_read(chat: StartChat) -> None:
    talk = await chat("a").exchange("one")
    behind = await memory_chats.unindexed("a", USER, MODEL)
    assert behind is not None
    await talk.exchange("two")

    await chat_index._index(behind)

    assert [content for _, content in await _stored()] == ["one", "user: one\ngaia: ok"]


async def test_a_vector_missing_for_a_passage_is_an_error_not_a_shift(chat: StartChat) -> None:
    await chat("a").exchange("one")
    with (
        patch.object(chat_index, "embed_batch", AsyncMock(return_value=[_vector("trip")])),
        pytest.raises(ValueError, match="zip"),
    ):
        await chat_index.index_chat("a", USER)


async def test_a_passage_is_filed_under_the_users_own_day_and_time(
    chat: StartChat, pg_engine: AsyncEngine
) -> None:
    await chat("a").exchange("the trip")
    async with pg_engine.begin() as connection:
        await connection.execute(text("UPDATE conversation_entries SET at = '2026-12-01 20:15+00'"))
    tokyo = AsyncMock(return_value=Timezone.parse("Asia/Tokyo"))
    with patch.object(chat_index, "resolve_user_timezone", tokyo):
        await chat_index.index_missing_chats()

    [found] = await memory_chats.nearest_said(USER, MODEL, _vector("trip"), PassageSearch(9))
    assert (found.chat, found.time) == (("a", date(2026, 12, 2)), time(5, 15))
    tokyo.assert_awaited_with(USER)


async def test_a_new_embedding_model_indexes_every_chat_again(chat: StartChat) -> None:
    await chat("a").exchange("hello")
    await chat_index.index_chat("a", USER)

    assert await memory_chats.unindexed("a", USER, MODEL) is None
    behind = await memory_chats.unindexed("a", USER, "another-model")
    assert behind is not None
    assert behind.read_after == 0


# ---- what is read again ----


async def _read_after(name: str) -> int | None:
    """Return the entry the next index run reads past, or None when nothing is waiting."""
    behind = await memory_chats.unindexed(name, USER, MODEL)
    return None if behind is None else behind.read_after


async def test_the_exchange_last_indexed_is_read_again_and_nothing_before_it(
    chat: StartChat,
) -> None:
    """Each chat by its own log and its own mark, however far another's reach."""
    talk = await (await chat("a").says("one")).exchange("two")
    other = await (await (await chat("b").exchange("x")).exchange("y")).exchange("z")
    await chat_index.index_missing_chats()

    await talk.exchange("three")
    assert await _read_after("a") == 1
    assert await _read_after("b") is None
    await other.hears("one more thing")
    assert await _read_after("b") == 6


async def test_a_message_indexed_before_its_reply_is_read_again_with_it(chat: StartChat) -> None:
    talk = await (await chat("a").says("one")).says("two")
    await chat_index.index_missing_chats()

    await talk.hears("ok")

    assert await _read_after("a") == 1


async def test_a_message_of_files_alone_opens_no_exchange(chat: StartChat) -> None:
    talk = await (await (await chat("a").exchange("one")).says(None)).hears("nice photo")
    await chat_index.index_missing_chats()

    await talk.hears("and the other one too")

    assert await _read_after("a") == 0


async def test_a_chat_gaia_opened_is_read_from_its_start(chat: StartChat) -> None:
    await (await chat("a").hears("good morning")).says("morning")

    assert await _read_after("a") == 0


async def test_only_what_follows_a_forgotten_stretch_is_read(chat: StartChat) -> None:
    talk = await chat("a").says("I am diabetic")
    await memory_chats.forget_chats(USER, "a")
    assert await _read_after("a") is None

    # What GAIA says before the user speaks again still answers the forgotten message.
    await talk.hears("noted")
    assert await _read_after("a") == 2
    await talk.says("lunch?")
    assert await _read_after("a") == 2

    await chat("b").says("hi")
    assert await _read_after("b") == 0


async def test_forgetting_an_indexed_chat_moves_the_next_read_past_it(chat: StartChat) -> None:
    talk = await (await chat("a").exchange("one")).exchange("two")
    await chat_index.index_missing_chats()
    await memory_chats.forget_chats(USER, "a")

    await talk.exchange("three")

    assert await _read_after("a") == 6


async def test_a_conversation_is_looked_up_by_its_name_and_owner(chat: StartChat) -> None:
    await chat("a").exchange("hello")
    await chat("b").exchange("hello")

    found = await memory_chats.unindexed("b", USER, MODEL)
    assert found is not None
    assert (found.conversation_id, found.user_id, found.log_head) == ("b", USER, 3)
    assert await memory_chats.unindexed("b", OTHER, MODEL) is None


async def test_the_catch_up_asks_for_one_page_past_the_last(chat: StartChat) -> None:
    for name in ("c", "a", "b"):
        await chat(name).exchange("hello")

    async def page(after: str, limit: int) -> list[str]:
        found = await memory_chats.unindexed_chats(MODEL, after=after, limit=limit)
        return [each.conversation_id for each in found]

    assert await page("", 2) == ["a", "b"]
    assert await page("a", 2) == ["b", "c"]

    with patch.object(memory_chats, "unindexed_chats", AsyncMock(return_value=[])) as asked:
        await chat_index.index_missing_chats(USER)
    asked.assert_awaited_once_with(MODEL, after="", limit=CHAT_INDEX_PAGE, user_id=USER)


# ---- what is stored ----


def _indexed(seq: int, content: str, kind: PassageKind = PassageKind.SAID) -> IndexedPassage:
    said_at = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
    return IndexedPassage(Passage(seq, kind, 0, said_at, content), said_at, _vector(content))


async def _put(chat: UnindexedChat, *found: IndexedPassage, model: str = MODEL) -> None:
    await memory_chats.store(chat, model, found)


async def test_reading_the_same_log_again_replaces_what_it_gave_before(chat: StartChat) -> None:
    await (await chat("a").says("one")).says("two")
    whole = UnindexedChat("a", USER, 2, 0)
    await _put(whole, _indexed(1, "one"), _indexed(2, "too"))

    await _put(whole, _indexed(1, "one"), _indexed(2, "two"))
    assert await _stored() == [("a", "one"), ("a", "two")]

    await _put(UnindexedChat("a", USER, 2, 1), _indexed(2, "two!"))
    assert await _stored() == [("a", "one"), ("a", "two!")]


async def test_a_new_model_leaves_nothing_of_the_old_one(chat: StartChat) -> None:
    await chat("a").exchange("hello")
    await chat_index.index_missing_chats()
    with patch.object(chat_index, "active_model", lambda: SimpleNamespace(name="newer")):
        await chat_index.index_missing_chats()

    async with memory_session() as session:
        assert set(await session.scalars(select(MemoryPassage.model))) == {"newer"}


async def test_the_last_message_forgotten_is_not_stored_by_an_older_read(chat: StartChat) -> None:
    await chat("a").says("I am diabetic")
    behind = await memory_chats.unindexed("a", USER, MODEL)
    assert behind is not None
    await memory_chats.forget_chats(USER, "a")

    await _put(behind, _indexed(1, "I am diabetic"))

    assert await _stored() == []


async def test_a_chats_messages_come_in_the_order_they_were_said(chat: StartChat) -> None:
    await chat("a").exchange("hello")
    await _put(
        UnindexedChat("a", USER, 3, 0),
        _indexed(3, "third"),
        _indexed(1, "first"),
        _indexed(2, "second"),
    )

    [said] = (await memory_chats.said_in(USER, [("a", DAY)])).values()

    assert [(passage.content, passage.time) for passage in said] == [
        ("first", time(9, 30)),
        ("second", time(9, 30)),
        ("third", time(9, 30)),
    ]


# ---- forgetting ----


async def test_marks_belong_to_one_conversation(chat: StartChat) -> None:
    await chat("a").exchange("one")
    await chat("b").exchange("two")
    await memory_chats.forget_exchanges(USER, [("a", 1)])

    assert await memory_chats.forgotten_exchanges("a", USER) == {1}
    assert await memory_chats.forgotten_exchanges("b", USER) == set()


@pytest.mark.parametrize(("held", "waits"), [("a", True), ("b", False)])
async def test_forgetting_waits_for_an_index_of_the_same_chat_only(
    chat: StartChat, held: str, waits: bool
) -> None:
    for name in ("a", "b"):
        await chat(name).exchange("hello")
    await chat_index.index_missing_chats()

    async with memory_session() as indexing:
        await indexing.execute(
            select(MemoryChat).where(MemoryChat.conversation_id == held).with_for_update()
        )
        forgetting_it = asyncio.create_task(memory_chats.forget_exchanges(USER, [("a", 1)]))
        done, _ = await asyncio.wait([forgetting_it], timeout=1)
        assert bool(done) is not waits
    await forgetting_it


async def test_one_chat_can_be_forgotten_and_the_rest_kept(chat: StartChat) -> None:
    for name in ("a", "b"):
        await chat(name).exchange("hello")
    await chat_index.index_missing_chats()

    await memory_chats.forget_chats(USER, "a")

    assert {name for name, _ in await _stored()} == {"b"}


async def test_forgetting_a_chat_with_nothing_said_forgets_nothing_said_later(
    chat: StartChat, pg_engine: AsyncEngine
) -> None:
    await ensure_postgres_conversation(pg_engine, "a", USER)
    await memory_chats.forget_chats(USER)

    await chat("a").says("hello")
    await chat_index.index_missing_chats()

    assert ("a", "hello") in await _stored()


async def _remember(content: str, conversation: str) -> str:
    [record] = await pg_store.insert_memories(
        [
            MemoryRecord(
                user_id=USER,
                kind=MemoryKind.FACT.value,
                content=content,
                category_path="health",
                source_type=MemorySourceType.CONVERSATION.value,
                source_conversation_id=conversation,
            )
        ]
    )
    return str(record.id)


@pytest.fixture
def picker(pg_engine: AsyncEngine) -> Iterator[None]:
    """Stand in for the model that reads the candidates: it picks every record that says trip."""

    async def pick(_subject: str, records: list[str], *, user_id: str) -> list[int]:
        return [number for number, record in enumerate(records, 1) if "trip" in record]

    async def embed(subject: str) -> list[float]:
        return _vector(subject)

    with (
        patch.object(forgetting, "pick_revealing", pick),
        patch.object(forgetting, "embed_query", embed),
        patch.object(forgetting, "consolidate_pending", AsyncMock()),
    ):
        yield


async def _journal(day: date, *lines: str) -> None:
    await pg_store.append_episode_entries(
        USER, day, [{"time": "", "text": line, "source": ""} for line in lines]
    )
    await pg_store.set_episode_summary(USER, day, "Planned the trip")
    await memory_vectors.upsert_episode(USER, day, MODEL, _vector("trip"))


@pytest.mark.regression
@pytest.mark.usefixtures("picker")
async def test_what_gives_a_subject_away_is_forgotten_everywhere_and_only_that(
    chat: StartChat, pg_engine: AsyncEngine
) -> None:
    """GAIA said a fact was gone, then named it from the journal in the next chat."""
    await (await chat("a").exchange("my trip")).exchange("lunch?")
    await chat("b").exchange("hello", "how was the trip?")
    today = datetime.now(UTC).date()
    await _journal(today, "Told GAIA about the trip", "Booked flights")
    trip, lunch = await _remember("Went on a trip", "a"), await _remember("Eats late", "a")
    await memory_vectors.upsert_memories(
        USER,
        MODEL,
        [(UUID(trip), _vector("trip")), (UUID(lunch), _vector("lunch"))],
    )

    # Nothing was indexed yet: people ask seconds after saying it.
    gone = await forgetting.forget_about(USER, "the trip")

    assert gone == forgetting.Forgotten(notes=1, exchanges=2, journal_lines=1)
    kept = [("a", "lunch?"), ("a", "user: lunch?\ngaia: ok")]
    assert await _stored() == kept
    await chat_index.index_missing_chats()
    assert await _stored() == kept
    memories = {
        str(row.id): row.is_forgotten
        for row in await pg_store.get_memories_by_ids(USER, [trip, lunch])
    }
    assert memories.get(trip, True) and not memories[lunch]
    [day] = await pg_store.get_episodes_range(USER, today, today)
    assert ([line.text for line in day.entries], day.summary) == (["Booked flights"], None)
    async with pg_engine.connect() as connection:
        assert not await connection.scalar(text("SELECT count(*) FROM memory_episode_embeddings"))


@pytest.mark.usefixtures("picker")
async def test_a_forgotten_exchange_stays_forgotten_under_a_new_model(chat: StartChat) -> None:
    await (await chat("a").exchange("my trip")).exchange("lunch?")
    await forgetting.forget_about(USER, "the trip")

    with patch.object(chat_index, "active_model", lambda: SimpleNamespace(name="newer")):
        await chat_index.index_missing_chats()

    async with memory_session() as session:
        newer = select(MemoryPassage.content).where(MemoryPassage.model == "newer")
        assert "my trip" not in set(await session.scalars(newer))


@pytest.mark.usefixtures("picker")
async def test_a_day_whose_every_line_is_forgotten_goes(chat: StartChat) -> None:
    await chat("a").exchange("lunch?")
    today = datetime.now(UTC).date()
    await _journal(today, "Told GAIA about the trip")

    await forgetting.forget_about(USER, "the trip")

    assert await pg_store.get_episodes_range(USER, today, today) == []


@pytest.mark.usefixtures("picker")
async def test_nothing_of_another_user_is_forgotten(chat: StartChat) -> None:
    await chat("theirs", OTHER).exchange("my trip")
    await chat_index.index_missing_chats()

    assert not await forgetting.forget_about(USER, "the trip")
    assert {name for name, _ in await _stored()} == {"theirs"}


@pytest.mark.regression
@pytest.mark.usefixtures("picker")
async def test_a_note_being_stored_as_the_user_asks_is_forgotten_too(
    chat: StartChat, lock_refused: asyncio.Event
) -> None:
    """Under load a note took two minutes to store, and landed after GAIA said it was gone."""
    await chat("a").exchange("my trip")
    marked, forget = asyncio.Event(), memory_chats.forget_exchanges

    async def forget_and_say_so(user_id: str, exchanges: list[Exchange]) -> None:
        await forget(user_id, exchanges)
        marked.set()

    with patch.object(memory_chats, "forget_exchanges", forget_and_say_so):
        asked = await _ask_while_a_note_is_stored(marked, lock_refused)

    assert (await asked).notes == 1


async def _ask_while_a_note_is_stored(
    marked: asyncio.Event, lock_refused: asyncio.Event
) -> asyncio.Task[Forgotten]:
    async with memory_lock(MEMORY_WRITE_LOCK_KEY.format(user_id=USER)).hold():
        asked = asyncio.create_task(forgetting.forget_about(USER, "the trip"))
        await asyncio.wait_for(marked.wait(), timeout=10)
        # A forget that did not wait for the note's lock would already have looked, and missed it.
        await asyncio.wait_for(lock_refused.wait(), timeout=10)
        note = await _remember("Went on a trip", "a")
        await memory_vectors.upsert_memories(USER, MODEL, [(UUID(note), _vector("trip"))])
    return asked


@pytest.mark.regression
@pytest.mark.parametrize("slow_step", ["extract_memories", "reconcile"])
async def test_learning_under_way_gives_way_to_forgetting(chat: StartChat, slow_step: str) -> None:
    """The note was saved seconds after GAIA said the fact was gone."""
    await chat("a").exchange("my trip")
    await chat_index.index_missing_chats()

    async def extract(*_: object, **__: object) -> ExtractedMemoryBatch:
        return ExtractedMemoryBatch(
            facts=[
                ExtractedFact(
                    content="Went on a trip",
                    shelf_life=MemoryShelfLife.DURABLE,
                    kind=MemoryKind.FACT,
                    category_path="travel",
                    importance=0.5,
                )
            ],
            episode_entries=["Told about a trip"],
        )

    working = extract if slow_step == "extract_memories" else ingestion.reconcile

    async def forget_during(*args: Any, **kwargs: Any) -> object:
        await memory_chats.forget_exchanges(USER, [("a", 1)])
        return await working(*args, **kwargs)

    with (
        patch.object(ingestion, "extract_memories", extract),
        patch.object(ingestion, slow_step, forget_during),
        patch.object(ingestion, "embed_batch", _embed),
    ):
        await ingestion.retain(
            USER,
            [{"role": "user", "content": "my trip"}],
            source_type=MemorySourceType.CONVERSATION,
            conversation_id="a",
        )

    assert (await pg_store.list_memories(USER, page=1, page_size=5))[1] == 0
    today = datetime.now(UTC).date()
    assert await pg_store.get_episodes_range(USER, today, today) == []


@pytest.mark.regression
async def test_closing_an_agenda_item_leaves_its_chat_searchable(chat: StartChat) -> None:
    """Every closed item emptied the search text of the chat it came from."""
    await chat("a").exchange("remind me to send the invoice")
    await chat_index.index_missing_chats()

    item = await _remember("Owes the invoice", "a")
    assert await management.retire_memory(USER, item, "agenda item resolved: sent")

    assert len(await _stored()) == 2


async def test_a_wipe_forgets_every_chat_and_only_the_users_own(chat: StartChat) -> None:
    await chat("a").exchange("one")
    await chat("b").exchange("two")
    await chat("theirs", OTHER).exchange("three")
    await chat_index.index_missing_chats()

    await memory_chats.forget_chats(USER)

    await chat_index.index_missing_chats()
    assert {name for name, _ in await _stored()} == {"theirs"}


async def test_forgetting_wins_over_an_index_already_under_way(chat: StartChat) -> None:
    await chat("a").exchange("I am diabetic")
    working = _embed

    async def slow(texts: list[str]) -> list[list[float]]:
        await memory_chats.forget_chats(USER, "a")
        return await working(texts)

    with patch.object(chat_index, "embed_batch", slow):
        await chat_index.index_chat("a", USER)

    assert await _stored() == []


async def test_gaias_answer_to_the_request_to_forget_is_not_kept(
    chat: StartChat, log: ConversationLogStore
) -> None:
    await chat("a").exchange("forget that I am diabetic", "")
    await memory_chats.forget_chats(USER, "a")
    late = Reply(
        id="late", reply_id="late", attempt_id="a", text="Forgot the diabetes.", imported=True
    )
    await log.append("a", USER, late)

    await chat_index.index_missing_chats()

    assert await _stored() == []


async def test_an_older_read_never_overwrites_a_newer_one(chat: StartChat) -> None:
    talk = await chat("a").exchange("one")
    stale = await memory_chats.unindexed("a", USER, MODEL)
    assert stale is not None
    await talk.exchange("two")
    await chat_index.index_chat("a", USER)

    await memory_chats.store(stale, MODEL, [])

    assert len(await _stored()) == 4


async def test_a_chat_deleted_meanwhile_is_not_indexed(
    chat: StartChat, pg_engine: AsyncEngine
) -> None:
    await chat("a").exchange("one")
    behind = await memory_chats.unindexed("a", USER, MODEL)
    assert behind is not None
    async with pg_engine.begin() as connection:
        await connection.execute(text("DELETE FROM conversations"))

    await memory_chats.store(behind, MODEL, [])

    assert await _stored() == []


# ---- searching ----


async def test_the_chat_closest_in_meaning_comes_first(chat: StartChat) -> None:
    await chat("a").exchange("lunch")
    await chat("b").exchange("the trip")
    await chat_index.index_missing_chats()

    assert await _found([]) == ["b", "a"]


async def test_a_rare_word_the_user_typed_outweighs_common_ones(chat: StartChat) -> None:
    """Counting matches alone, the chats that say both common words would win."""
    for name in ("a", "b", "c", "d"):
        await chat(name).exchange("planning a visit", "Balthazar is lovely")
    await chat("z").exchange("was it Balthazar?")
    await chat_index.index_missing_chats()

    ranked = await _by_words(["a", "balthazar", "visit"])

    assert ranked[0][0] == "z"
    assert {name for name, _, _ in ranked} == {"a", "b", "c", "d", "z"}


async def _by_words(words: list[str]) -> list[tuple[str, date, float]]:
    async with memory_session() as session:
        statement = _chats_by_words(_searched(USER, MODEL, TimeWindow()), words)
        return [(name, day, score) for name, day, score in (await session.execute(statement)).all()]


async def _on_two_days(chat: StartChat, pg_engine: AsyncEngine) -> None:
    """Index "telegram", which says "the harbour" on December 1 and 2, and "b", which never does."""
    await (await chat("telegram").exchange("the harbour")).exchange("the harbour again")
    await chat("b").exchange("lunch")
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE conversation_entries SET at = CASE WHEN seq > 3"
                " THEN timestamptz '2026-12-02 12:00+00' ELSE timestamptz '2026-12-01 12:00+00' END"
            )
        )
    await chat_index.index_missing_chats()


async def test_a_word_weighs_by_how_few_of_the_days_chats_say_it(
    chat: StartChat, pg_engine: AsyncEngine
) -> None:
    """BM25's idf: 2 of the 3 days say it. A word as common as "the" is searched like any other."""
    await _on_two_days(chat, pg_engine)
    weight = pytest.approx(math.log(1 + (3 - 2 + 0.5) / (2 + 0.5)))

    newer, older = date(2026, 12, 2), date(2026, 12, 1)
    assert await _by_words(["harbour"]) == [
        ("telegram", newer, weight),
        ("telegram", older, weight),
    ]
    assert len(await _by_words(["the"])) == 2


async def test_of_chats_that_say_it_alike_the_newest_comes_first(
    chat: StartChat, pg_engine: AsyncEngine
) -> None:
    talk = chat("telegram")
    for _ in range(6):
        await talk.exchange("the harbour")
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE conversation_entries SET at = timestamptz '2026-12-01 12:00+00'"
                " + ((seq - 1) / 3) * interval '1 day'"
            )
        )
    await chat_index.index_missing_chats()

    days = [day.day for _, day, _ in await _by_words(["harbour"])]

    assert days == [6, 5, 4, 3, 2, 1]


async def test_only_so_many_chats_are_ranked(chat: StartChat, pg_engine: AsyncEngine) -> None:
    await _on_two_days(chat, pg_engine)

    with patch.object(memory_chats, "CHAT_CANDIDATES", 1):
        assert len(await _by_words(["harbour"])) == 1
        assert len(await _found([])) == 1


async def test_meaning_counts_for_more_than_words_only_as_much_as_it_is_given(
    chat: StartChat,
) -> None:
    await chat("near").exchange("the trip")
    await chat("typed").exchange("Balthazar")
    await chat_index.index_missing_chats()

    # Level at 1/61 - 1/62, a 61st of 1/62: just above it, the typed word decides.
    with patch.object(memory_chats, "CHAT_WORDS_WEIGHT", 0.02):
        assert await _found(["balthazar"]) == ["typed", "near"]


async def test_words_are_matched_in_any_script(chat: StartChat) -> None:
    await chat("en").exchange("the trip")
    await chat("hi").exchange("मुझे चाय पसंद है")
    await chat_index.index_missing_chats()

    assert await _found(["चाय"]) == ["hi", "en"]
    assert await _found(["nothing"]) == ["en", "hi"]


async def test_one_endless_conversation_is_a_chat_per_day(
    chat: StartChat, pg_engine: AsyncEngine
) -> None:
    talk = await chat("telegram").exchange("lunch")
    await talk.exchange("the trip")
    async with pg_engine.begin() as connection:
        for first, day in ((0, 1), (3, 2)):
            await connection.execute(
                text("UPDATE conversation_entries SET at = :at WHERE seq > :first"),
                {"at": datetime(2026, 12, day, 12, tzinfo=UTC), "first": first},
            )
    await chat_index.index_missing_chats()

    chats = await memory_chats.nearest_chats(USER, MODEL, _vector("trip"), [], 1)

    assert chats == [("telegram", date(2026, 12, 2))]
    said = await memory_chats.said_in(USER, chats)
    assert {chat: [p.content for p in found] for chat, found in said.items()} == {
        chats[0]: ["the trip"]
    }
    assert await memory_chats.said_in(USER, []) == {}
    assert await _found([], window=TimeWindow(until=DAY)) == ["telegram"]
    assert await _found([], window=TimeWindow(since=date(2026, 12, 3))) == []


async def test_another_users_chats_are_never_found(chat: StartChat) -> None:
    await chat("theirs", OTHER).exchange("the trip")
    await chat_index.index_missing_chats()

    assert await _found(["trip"]) == []
    for nearest in (memory_chats.nearest_said, memory_chats.nearest_exchanges):
        assert await nearest(USER, MODEL, _vector("trip"), PassageSearch(9)) == []


async def test_the_closest_exchange_comes_first_and_no_more_than_asked(chat: StartChat) -> None:
    for name, message in (("a", "lunch"), ("b", "the trip"), ("c", "dinner")):
        await chat(name).exchange(message)
    await chat_index.index_missing_chats()

    [found] = await memory_chats.nearest_exchanges(USER, MODEL, _vector("trip"), PassageSearch(1))

    assert found.content == "user: the trip\ngaia: ok"


async def test_passages_are_found_by_kind_the_closest_first(chat: StartChat) -> None:
    await (await chat("a").exchange("lunch", "a trip?")).exchange("the trip", "nice")
    await chat_index.index_missing_chats()

    said = await memory_chats.nearest_said(USER, MODEL, _vector("trip"), PassageSearch(9))
    exchanges = await memory_chats.nearest_exchanges(USER, MODEL, _vector("trip"), PassageSearch(9))

    assert [passage.content for passage in said] == ["the trip", "lunch"]
    [closest] = await memory_chats.nearest_said(USER, MODEL, _vector("trip"), PassageSearch(1))
    assert closest.content == "the trip"
    assert sorted(passage.content for passage in exchanges) == [
        "user: lunch\ngaia: a trip?",
        "user: the trip\ngaia: nice",
    ]


@pytest.mark.regression
async def test_an_aside_in_a_long_message_is_found_and_shown(chat: StartChat) -> None:
    """Whom they had lunch with was lost: the message it was in was about advertising."""
    about = "I need tips on advertising for my small shop in the old town. " * 15
    aside = "By the way, the trip was lovely and I want to go again."
    await chat("a").exchange(about + aside)
    await chat("b").exchange("a trip is what I would like to talk about. Or maybe something else")
    await chat_index.index_missing_chats()

    first, second = await memory_chats.nearest_said(USER, MODEL, _vector("trip"), PassageSearch(9))

    assert (first.chat[0], first.closest) == ("a", aside)
    assert first.excerpt(100) == f"{about[:100]} ... {aside}"
    assert second.chat[0] == "b"


async def test_a_message_found_as_a_whole_is_not_shown_twice(chat: StartChat) -> None:
    """Cut, then repeated in full as the sentence it was found by."""
    await chat("a").exchange("the trip " * 60)
    await chat_index.index_missing_chats()

    [found] = await memory_chats.nearest_said(USER, MODEL, _vector("trip"), PassageSearch(9))

    assert found.excerpt(100) == ("the trip " * 60)[:100]


async def test_only_passages_close_enough_are_found(chat: StartChat) -> None:
    await (await chat("a").exchange("lunch")).exchange("the trip")
    await chat_index.index_missing_chats()

    near = await memory_chats.nearest_said(
        USER, MODEL, _vector("trip"), PassageSearch(9, min_similarity=1.0)
    )

    assert [passage.content for passage in near] == ["the trip"]


async def test_the_current_chats_last_days_are_left_out(
    chat: StartChat, pg_engine: AsyncEngine
) -> None:
    """A messaging chat never ends: its older days are out of view, and are found."""
    talk = await chat("telegram").exchange("the trip two days ago")
    await (await talk.exchange("the trip yesterday")).exchange("the trip today")
    await chat("other").exchange("the trip elsewhere")
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE conversation_entries SET at = CASE"
                " WHEN seq > 6 OR conversation_id = 'other' THEN now()"
                " WHEN seq > 3 THEN now() - interval '1 day' ELSE now() - interval '2 days' END"
            )
        )
    await chat_index.index_missing_chats()

    near = await memory_chats.nearest_said(
        USER, MODEL, _vector("trip"), PassageSearch(9, in_view="telegram")
    )

    assert {passage.content for passage in near} == {"the trip two days ago", "the trip elsewhere"}
