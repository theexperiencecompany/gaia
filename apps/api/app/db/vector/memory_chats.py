"""The search index over past chats: passages cut from the conversation log, and how far each chat is indexed.

A chat found by a search is one conversation on one day: on a messaging app a conversation
never ends.
"""

from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from time import monotonic

from sqlalchemy import (
    ColumnElement,
    Label,
    Select,
    Text,
    case,
    cast,
    delete,
    distinct,
    func,
    literal,
    select,
    tuple_,
)
from sqlalchemy.dialects.postgresql import ARRAY, array, insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.chat import ConversationSource
from app.constants.memory import (
    CHAT_CANDIDATES,
    CHAT_PASSAGES_EXIST_CACHE_KEY,
    CHAT_PASSAGES_EXIST_CACHE_TTL,
    CHAT_WORDS_WEIGHT,
    PassageKind,
)
from app.db.live_parents import live_parents
from app.db.memory_scope import TimeWindow
from app.db.pgvector import cosine_similarity, shortened
from app.db.redis import redis_cache
from app.db.tables.conversations import ConversationEntryRow as Entry, ConversationRow
from app.db.tables.memory import MemoryChat, MemoryForgottenExchange, MemoryPassage
from app.memory.fusion import fuse
from app.memory.pg_store._session import memory_session
from app.models.conversation_log_models import EntryKind
from shared.py.wide_events import log

#: A conversation and the log entry that opens one of its exchanges.
Exchange = tuple[str, int]
#: A conversation and the user's local day.
ChatDay = tuple[str, date]

#: Conversations GAIA holds with itself: a workflow's "user" message is a generated instruction.
_AUTOMATED = (ConversationSource.WORKFLOW_SYSTEM.value, ConversationSource.BACKGROUND.value)

_PASSAGES_NONE = "0"
_PASSAGES_MULTI = "multi"
_PASSAGES_LEGACY_TRUE = "1"
_PASSAGES_HINT_TTL_SECONDS = 30.0
_PASSAGES_HINT_MAX = 4_096
#: Short-TTL process hint mirroring CHAT_PASSAGES_EXIST_CACHE_KEY for non-blocking turn prep.
_passages_hint: dict[tuple[str, str], tuple[float, str]] = {}


def _remember_passages_state(user_id: str, model: str, state: str) -> None:
    now = monotonic()
    if len(_passages_hint) >= _PASSAGES_HINT_MAX:
        for stale in [
            key for key, (ts, _) in _passages_hint.items() if now - ts > _PASSAGES_HINT_TTL_SECONDS
        ]:
            del _passages_hint[stale]
        if len(_passages_hint) >= _PASSAGES_HINT_MAX:
            _passages_hint.pop(next(iter(_passages_hint)), None)
    _passages_hint[(user_id, model)] = (now, state)


def _forget_passages_state(user_id: str) -> None:
    for key in [k for k in _passages_hint if k[0] == user_id]:
        del _passages_hint[key]


def _cached_has_passages(cached: str, exclude_conversation_id: str | None) -> bool:
    if cached == _PASSAGES_NONE:
        return False
    if cached in (_PASSAGES_MULTI, _PASSAGES_LEGACY_TRUE):
        return True
    return exclude_conversation_id is None or cached != exclude_conversation_id


def cached_has_passages_hint(
    user_id: str, model: str, exclude_conversation_id: str | None = None
) -> bool | None:
    """Return the fresh in-process passage-existence hint, or None when unknown/expired."""
    entry = _passages_hint.get((user_id, model))
    if entry is None:
        return None
    ts, state = entry
    if monotonic() - ts > _PASSAGES_HINT_TTL_SECONDS:
        _passages_hint.pop((user_id, model), None)
        return None
    return _cached_has_passages(state, exclude_conversation_id)


async def _has_older_passages_in_chat(
    session: AsyncSession, user_id: str, conversation_id: str, model: str
) -> bool:
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    row = await session.scalar(
        select(MemoryPassage.seq)
        .where(
            MemoryPassage.user_id == user_id,
            MemoryPassage.conversation_id == conversation_id,
            MemoryPassage.model == model,
            MemoryPassage.date < yesterday,
        )
        .limit(1)
    )
    return row is not None


async def _query_passages_cache_value(user_id: str, model: str) -> str:
    async with memory_session() as session:
        rows = list(
            (
                await session.scalars(
                    select(MemoryChat.conversation_id)
                    .where(
                        MemoryChat.user_id == user_id,
                        MemoryChat.model == model,
                        MemoryChat.indexed_through > 0,
                    )
                    .limit(2)
                )
            ).all()
        )
        if not rows:
            return _PASSAGES_NONE
        if len(rows) > 1:
            return _PASSAGES_MULTI
        only_conv = rows[0]
        if await _has_older_passages_in_chat(session, user_id, only_conv, model):
            return _PASSAGES_MULTI
        return only_conv


async def _has_other_or_older_passages(user_id: str, model: str, conversation_id: str) -> bool:
    async with memory_session() as session:
        other = await session.scalar(
            select(MemoryChat.conversation_id)
            .where(
                MemoryChat.user_id == user_id,
                MemoryChat.model == model,
                MemoryChat.indexed_through > 0,
                MemoryChat.conversation_id != conversation_id,
            )
            .limit(1)
        )
        if other is not None:
            return True
        return await _has_older_passages_in_chat(session, user_id, conversation_id, model)


async def _seed_passages_cache(
    chat: "UnindexedChat", model: str, found: Sequence["IndexedPassage"]
) -> None:
    client = redis_cache.redis
    if not found or client is None:
        return
    cache_key = CHAT_PASSAGES_EXIST_CACHE_KEY.format(user_id=chat.user_id, model=model)
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    try:
        if any(each.said_at.date() < yesterday for each in found):
            next_val = _PASSAGES_MULTI
        else:
            existing = await client.get(cache_key)
            if existing in (_PASSAGES_MULTI, _PASSAGES_LEGACY_TRUE):
                next_val = _PASSAGES_MULTI
            elif existing in (_PASSAGES_NONE, chat.conversation_id):
                next_val = chat.conversation_id
            elif existing is not None or await _has_other_or_older_passages(
                chat.user_id, model, chat.conversation_id
            ):
                next_val = _PASSAGES_MULTI
            else:
                next_val = chat.conversation_id
        await client.set(cache_key, next_val, ex=CHAT_PASSAGES_EXIST_CACHE_TTL)
        _remember_passages_state(chat.user_id, model, next_val)
    except Exception as e:
        log.warning("Chat passages cache seed failed", error=str(e), error_type=type(e).__name__)


@dataclass(frozen=True)
class Passage:
    """A searchable stretch of a conversation, named by the log entry that opens its exchange."""

    seq: int
    kind: PassageKind
    part: int
    at: datetime
    content: str


@dataclass(frozen=True)
class IndexedPassage:
    """A passage ready to store: when it was said on the user's clock, and its vector."""

    passage: Passage
    said_at: datetime
    embedding: Sequence[float]


@dataclass(frozen=True)
class UnindexedChat:
    """A conversation whose log is ahead of its index, and the entry its next read starts after."""

    conversation_id: str
    user_id: str
    log_head: int
    read_after: int


@dataclass(frozen=True)
class PassageSearch:
    """How many passages to look for, and what to leave out."""

    n: int
    window: TimeWindow = field(default_factory=TimeWindow)
    min_similarity: float | None = None
    #: The conversation being answered in: what was said there today or yesterday is already in
    #: front of the reader.
    in_view: str | None = None


@dataclass(frozen=True)
class ChatPassage:
    """A user's message or an exchange, word for word, and when it was said on their clock."""

    chat: ChatDay
    time: time
    seq: int
    content: str
    #: The sentence it was found by, which may lie past where content is cut; empty when the whole was.
    closest: str = ""

    def excerpt(self, max_chars: int) -> str:
        """Return the content cut to max_chars, with the sentence that was found when the cut loses it."""
        shown = self.content[:max_chars]
        return shown if self.closest in shown else f"{shown} ... {self.closest}"


def _of(
    table: type[ConversationRow | MemoryChat | MemoryForgottenExchange | MemoryPassage],
    conversation_id: str,
    user_id: str,
) -> ColumnElement[bool]:
    """Match a conversation and its owner together, as every key that names one does."""
    return tuple_(table.conversation_id, table.user_id) == tuple_(
        literal(conversation_id), literal(user_id)
    )


# ---- the index ----


async def unindexed(conversation_id: str, user_id: str, model: str) -> UnindexedChat | None:
    """Return the conversation when its log holds something not indexed under model."""
    found = await _unindexed(model, _of(ConversationRow, conversation_id, user_id))
    return found[0] if found else None


async def unindexed_chats(
    model: str, *, after: str, limit: int, user_id: str | None = None
) -> list[UnindexedChat]:
    """Return the next conversations past after, of one user or all, whose log is ahead of their index."""
    of_user = [] if user_id is None else [ConversationRow.user_id == user_id]
    return await _unindexed(model, ConversationRow.conversation_id > after, *of_user, limit=limit)


async def _unindexed(
    model: str, *which: ColumnElement[bool], limit: int | None = None
) -> list[UnindexedChat]:
    indexed = case((MemoryChat.model == model, MemoryChat.indexed_through), else_=0)
    forgotten = func.coalesce(MemoryChat.forgotten_through, 0)

    def opener(seq: ColumnElement[int], *within: ColumnElement[bool]) -> ColumnElement[int]:
        return (
            select(seq)
            .where(
                tuple_(Entry.conversation_id, Entry.user_id)
                == tuple_(ConversationRow.conversation_id, ConversationRow.user_id),
                Entry.kind == EntryKind.USER_MESSAGE.value,
                Entry.text.is_not(None),
                Entry.seq > forgotten,
                *within,
            )
            .correlate(ConversationRow, MemoryChat)
            .scalar_subquery()
        )

    # The last indexed exchange is read again: GAIA may have said more in it since. Right after
    # a forgotten stretch, what GAIA says before the user speaks again still answers that stretch.
    read_from = func.coalesce(
        opener(func.max(Entry.seq), Entry.seq <= indexed),
        case((forgotten > 0, opener(func.min(Entry.seq))), else_=1),
        ConversationRow.log_head + 1,
    )
    statement = (
        select(
            ConversationRow.conversation_id,
            ConversationRow.user_id,
            ConversationRow.log_head,
            read_from - 1,
        )
        .outerjoin(MemoryChat)
        .where(
            *which,
            ConversationRow.log_head > indexed,
            ConversationRow.log_head > forgotten,
            ConversationRow.system_purpose.is_(None),
            ConversationRow.is_onboarding_demo.is_(False),
            ConversationRow.source.not_in(_AUTOMATED),
        )
        .order_by(ConversationRow.conversation_id)
        .limit(limit)
    )
    async with memory_session() as session:
        rows = (await session.execute(statement)).all()
    return [UnindexedChat(*row) for row in rows]


async def store(chat: UnindexedChat, model: str, found: Sequence[IndexedPassage]) -> None:
    """Replace what the index holds past chat.read_after, and record that it reaches chat.log_head.

    Nothing is written for a conversation deleted meanwhile, nor over a newer read of it, and
    what the user had forgotten meanwhile is left out.
    """
    this = _of(MemoryChat, chat.conversation_id, chat.user_id)
    async with memory_session() as session:
        alive = await session.scalars(
            live_parents(
                ConversationRow.conversation_id,
                ConversationRow.user_id,
                chat.user_id,
                {chat.conversation_id},
            )
        )
        if not alive.all():
            return
        await session.execute(
            pg_insert(MemoryChat)
            .values(conversation_id=chat.conversation_id, user_id=chat.user_id)
            .on_conflict_do_nothing()
        )
        state = (await session.scalars(select(MemoryChat).where(this).with_for_update())).one()
        if state.model == model and state.indexed_through > chat.log_head:
            return
        forgotten = await _forgotten_exchanges(session, chat.conversation_id, chat.user_id)
        await session.execute(
            delete(MemoryPassage).where(
                _of(MemoryPassage, chat.conversation_id, chat.user_id),
                MemoryPassage.seq > chat.read_after,
            )
        )
        session.add_all(
            MemoryPassage(
                conversation_id=chat.conversation_id,
                user_id=chat.user_id,
                model=model,
                seq=each.passage.seq,
                kind=each.passage.kind.value,
                part=each.passage.part,
                date=each.said_at.date(),
                time=f"{each.said_at:%H:%M}",
                content=each.passage.content,
                embedding=shortened(each.embedding),
            )
            for each in found
            if each.passage.seq > state.forgotten_through and each.passage.seq not in forgotten
        )
        state.model, state.indexed_through = model, chat.log_head
        await session.commit()
    await _seed_passages_cache(chat, model, found)


async def has_passages(
    user_id: str, model: str, exclude_conversation_id: str | None = None
) -> bool:
    """Return False when Redis/Postgres confirms user_id has zero searchable chat passages for model.

    When exclude_conversation_id is given, a user whose only recent passages live in that
    conversation returns False so callers skip an embed + HNSW scan guaranteed to return 0 rows.
    When Redis is unavailable (e.g. unit tests), returns True so callers fall through cleanly.
    """
    client = redis_cache.redis
    if client is None:
        return True
    cache_key = CHAT_PASSAGES_EXIST_CACHE_KEY.format(user_id=user_id, model=model)
    try:
        cached = await client.get(cache_key)
        if cached is not None:
            _remember_passages_state(user_id, model, cached)
            return _cached_has_passages(cached, exclude_conversation_id)
    except Exception as e:
        log.warning("Chat passages cache read failed", error=str(e), error_type=type(e).__name__)
        return True
    cache_val = await _query_passages_cache_value(user_id, model)
    _remember_passages_state(user_id, model, cache_val)
    try:
        await client.set(cache_key, cache_val, ex=CHAT_PASSAGES_EXIST_CACHE_TTL)
    except Exception as e:
        log.warning("Chat passages cache write failed", error=str(e), error_type=type(e).__name__)
    return _cached_has_passages(cache_val, exclude_conversation_id)


async def _forgotten_exchanges(
    session: AsyncSession, conversation_id: str, user_id: str
) -> set[int]:
    found = await session.scalars(
        select(MemoryForgottenExchange.seq).where(
            _of(MemoryForgottenExchange, conversation_id, user_id)
        )
    )
    return set(found)


async def forgotten_exchanges(conversation_id: str, user_id: str) -> set[int]:
    """Return the exchanges of a conversation the user had forgotten."""
    async with memory_session() as session:
        return await _forgotten_exchanges(session, conversation_id, user_id)


async def forget_exchanges(user_id: str, exchanges: Collection[Exchange]) -> None:
    """Drop exchanges from the index, and never index them again."""
    if not exchanges:
        return
    named = {(user_id, conversation) for conversation, _ in exchanges}
    of_them = tuple_(MemoryChat.user_id, MemoryChat.conversation_id).in_(named)
    chats = select(MemoryChat).where(of_them)  # pragma: no mutate — read for its lock alone
    # In one order for every caller, so two never deadlock.
    chats = chats.order_by(MemoryChat.conversation_id)  # pragma: no mutate
    async with memory_session() as session:
        # The chat's row is what store() locks, so an index under way sees the marks or waits.
        await session.execute(chats.with_for_update())
        await session.execute(
            pg_insert(MemoryForgottenExchange)
            .values(
                [
                    {"conversation_id": conversation, "seq": seq, "user_id": user_id}
                    for conversation, seq in sorted(exchanges)
                ]
            )
            .on_conflict_do_nothing()
        )
        await session.execute(
            delete(MemoryPassage).where(
                tuple_(MemoryPassage.user_id, MemoryPassage.conversation_id, MemoryPassage.seq).in_(
                    [(user_id, *exchange) for exchange in sorted(exchanges)]
                )
            )
        )
        await session.commit()


async def forget_chats(user_id: str, conversation_id: str | None = None) -> None:
    """Drop what was said so far in a conversation, or in all of the user's, and never index it again."""
    said_so_far = select(
        ConversationRow.conversation_id,
        ConversationRow.user_id,
        func.coalesce(ConversationRow.log_head, 0),
    ).where(ConversationRow.user_id == user_id)
    passages = delete(MemoryPassage).where(MemoryPassage.user_id == user_id)
    if conversation_id is not None:
        said_so_far = said_so_far.where(ConversationRow.conversation_id == conversation_id)
        passages = passages.where(MemoryPassage.conversation_id == conversation_id)
    # In one order for every caller, so two never deadlock.
    said_so_far = said_so_far.order_by(ConversationRow.conversation_id)  # pragma: no mutate
    mark = pg_insert(MemoryChat).from_select(
        ["conversation_id", "user_id", "forgotten_through"], said_so_far
    )
    async with memory_session() as session:
        await session.execute(
            mark.on_conflict_do_update(
                index_elements=[MemoryChat.conversation_id, MemoryChat.user_id],
                set_={"forgotten_through": mark.excluded.forgotten_through},
            )
        )
        await session.execute(passages)
        await session.commit()
    _forget_passages_state(user_id)
    if redis_cache.redis is not None:
        try:
            pattern = CHAT_PASSAGES_EXIST_CACHE_KEY.format(user_id=user_id, model="*")
            keys = [key async for key in redis_cache.redis.scan_iter(match=pattern)]
            if keys:
                await redis_cache.redis.delete(*keys)
        except Exception as e:
            log.warning(
                "Chat passages cache invalidation failed",
                error=str(e),
                error_type=type(e).__name__,
            )


# ---- the search ----


#: The text search configuration that neither stems nor drops a word, as the index is built with.
_AS_TYPED = "simple"


def _searched(user_id: str, model: str, window: TimeWindow) -> list[ColumnElement[bool]]:
    return [
        MemoryPassage.user_id == user_id,
        MemoryPassage.model == model,
        *window.covers_day(MemoryPassage.date),
    ]


async def nearest_chats(
    user_id: str,
    model: str,
    query: Sequence[float],
    words: Sequence[str],
    n: int,
    *,
    window: TimeWindow = TimeWindow(),
) -> list[ChatDay]:
    """Return up to n of the user's chats, the one most likely meant first.

    Two rankings are fused: a chat's passage closest in meaning, and the rare words of the
    query the user typed in it.
    """
    searched = _searched(user_id, model, window)
    closest = func.max(cosine_similarity(MemoryPassage.embedding, shortened(query)))
    by_meaning = (
        select(MemoryPassage.conversation_id, MemoryPassage.date)
        .where(*searched)
        .group_by(MemoryPassage.conversation_id, MemoryPassage.date)
        .order_by(closest.desc())
        .limit(CHAT_CANDIDATES)
    )
    async with memory_session() as session:
        meant: list[ChatDay] = [
            (chat, day) for chat, day in (await session.execute(by_meaning)).all()
        ]
        typed: list[ChatDay] = []
        if words:
            by_words = _chats_by_words(searched, words)
            typed = [(chat, day) for chat, day, _ in (await session.execute(by_words)).all()]
    return fuse((1.0, meant), (CHAT_WORDS_WEIGHT, typed))[:n]


def _chats_by_words(
    searched: list[ColumnElement[bool]], words: Sequence[str]
) -> Select[tuple[str, date, float]]:
    """Select the chats where the user typed the query's words, and how rare the words are (BM25's idf)."""
    word = func.unnest(cast(array(words), ARRAY(Text))).table_valued("word").render_derived()
    typed = (
        select(word.c.word, MemoryPassage.conversation_id, MemoryPassage.date)
        .join(word, MemoryPassage.said_tsv.op("@@")(func.plainto_tsquery(_AS_TYPED, word.c.word)))
        .where(*searched)
        .distinct()
        .cte()
    )
    found = select(typed.c.word, func.count().label("chats")).group_by(typed.c.word).cte()
    every = (
        select(func.count(distinct(tuple_(MemoryPassage.conversation_id, MemoryPassage.date))))
        .where(*searched)
        .scalar_subquery()
    )
    rarity = func.sum(func.ln(1 + (every - found.c.chats + 0.5) / (found.c.chats + 0.5)))
    return (
        select(typed.c.conversation_id, typed.c.date, rarity)
        .join(found, found.c.word == typed.c.word)
        .group_by(typed.c.conversation_id, typed.c.date)
        .order_by(rarity.desc(), typed.c.date.desc())
        .limit(CHAT_CANDIDATES)
    )


async def said_in(user_id: str, chats: Sequence[ChatDay]) -> dict[ChatDay, list[ChatPassage]]:
    """Return what the user said in each chat, in the order they said it."""
    if not chats:
        return {}
    statement = (
        _passages()
        .where(
            MemoryPassage.kind == PassageKind.SAID.value,
            tuple_(MemoryPassage.user_id, MemoryPassage.conversation_id, MemoryPassage.date).in_(
                [(user_id, *chat) for chat in chats]
            ),
        )
        .order_by(MemoryPassage.seq)
    )
    said: dict[ChatDay, list[ChatPassage]] = defaultdict(list)
    for passage in await _read(statement):
        said[passage.chat].append(passage)
    return dict(said)


async def nearest_said(
    user_id: str, model: str, query: Sequence[float], wanted: PassageSearch
) -> list[ChatPassage]:
    """Return the messages closest to the query as a whole or in one of their sentences, best first."""
    similarity = cosine_similarity(MemoryPassage.embedding, shortened(query))
    message = (MemoryPassage.conversation_id, MemoryPassage.seq)
    sentence = case(
        (MemoryPassage.kind == PassageKind.SENTENCE.value, MemoryPassage.content), else_=""
    )
    # One row per message: its closest passage.
    found = (
        select(*message, sentence.label("closest"), similarity)
        .distinct(*message)
        .where(
            *_wanted(user_id, model, wanted, similarity),
            MemoryPassage.kind.in_([PassageKind.SAID.value, PassageKind.SENTENCE.value]),
        )
        .order_by(*message, similarity.desc())
        .subquery()
    )
    return await _read(
        _passages(found.c.closest)
        .join(
            found,
            (found.c.conversation_id == MemoryPassage.conversation_id)
            & (found.c.seq == MemoryPassage.seq),
        )
        .where(MemoryPassage.kind == PassageKind.SAID.value)
        .order_by(found.c.similarity.desc())
        .limit(wanted.n)
    )


async def nearest_exchanges(
    user_id: str, model: str, query: Sequence[float], wanted: PassageSearch
) -> list[ChatPassage]:
    """Return the stretches of an exchange closest to the query, best first."""
    similarity = cosine_similarity(MemoryPassage.embedding, shortened(query))
    return await _read(
        _passages()
        .where(
            *_wanted(user_id, model, wanted, similarity),
            MemoryPassage.kind == PassageKind.EXCHANGE.value,
        )
        .order_by(similarity.desc())
        .limit(wanted.n)
    )


#: The columns a ChatPassage is read from.
_PassageRows = Select[tuple[str, date, str, int, str, str]]


def _passages(closest: ColumnElement[str] = literal("")) -> _PassageRows:
    return select(
        MemoryPassage.conversation_id,
        MemoryPassage.date,
        MemoryPassage.time,
        MemoryPassage.seq,
        MemoryPassage.content,
        closest,
    )


async def _read(statement: _PassageRows) -> list[ChatPassage]:
    async with memory_session() as session:
        rows = (await session.execute(statement)).all()
    return [
        ChatPassage((chat, day), time.fromisoformat(clock), seq, content, closest)
        for chat, day, clock, seq, content, closest in rows
    ]


def _wanted(
    user_id: str, model: str, wanted: PassageSearch, similarity: Label[float]
) -> list[ColumnElement[bool]]:
    within = _searched(user_id, model, wanted.window)
    if wanted.min_similarity is not None:
        within.append(similarity >= wanted.min_similarity)
    if wanted.in_view is not None:
        today = datetime.now(UTC).date()  # pragma: no mutate — tests run on a UTC clock
        yesterday = today - timedelta(days=1)
        within.append(
            (MemoryPassage.conversation_id != wanted.in_view) | (MemoryPassage.date < yesterday)
        )
    return within
