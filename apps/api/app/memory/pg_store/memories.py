"""CRUD for the canonical memories table.

Purely storage: no LLM calls, no embedding calls. Lineage rules live here
(supersession chains, soft forgetting, the read-time forget_after
filter); everything semantic happens upstream in the engine.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast as typing_cast
import uuid

from sqlalchemy import ARRAY, ColumnElement, Select, cast, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import UUID, array as pg_array
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.memory import (
    AGENDA_CATEGORY_PATH,
    AGENDA_ITEM_TTL_DAYS,
    CORE_EXPERIENCE_MIN_IMPORTANCE,
    EXPIRY_SWEEP_BATCH_SIZE,
    FORGET_REASON_MAX_CHARS,
    MemoryKind,
    MemoryRelationType,
    MemoryShelfLife,
)
from app.db.live_parents import live_parents
from app.db.tables.conversations import ConversationRow
from app.db.tables.memory import MemoryEntityLink, MemoryRecord
from app.db.typed_sql import typed_sql
from app.memory.pg_store._session import (
    LIKE_ESCAPE_CHAR,
    escape_like,
    memory_session,
    rowcount,
)

_EXPIRY_FORGET_REASON = "expired"


def _not_expired_clause() -> ColumnElement[bool]:
    """Read-time expiry filter, belt to sweep_expired_memories' braces.

    The nightly sweep is what actually retires an expired row; this clause
    keeps one from being read in the window between expiring and being swept.
    """
    return (MemoryRecord.forget_after.is_(None)) | (MemoryRecord.forget_after > datetime.now(UTC))


def _active_memories_query(user_id: str) -> Select[tuple[MemoryRecord]]:
    """Return the base query for live memories: latest, not forgotten, not expired."""
    return select(MemoryRecord).where(
        MemoryRecord.user_id == user_id,
        MemoryRecord.is_latest.is_(True),
        MemoryRecord.is_forgotten.is_(False),
        _not_expired_clause(),
    )


async def _clear_gone_sources(session: AsyncSession, records: Sequence[MemoryRecord]) -> None:
    """Empty the source of each record whose conversation the user deleted while it was learned."""
    named: dict[str, set[str]] = {}
    for record in records:
        if record.source_conversation_id is not None:
            named.setdefault(record.user_id, set()).add(record.source_conversation_id)
    live: set[tuple[str, str]] = set()
    for user_id, conversation_ids in named.items():
        statement = live_parents(
            ConversationRow.conversation_id, ConversationRow.user_id, user_id, conversation_ids
        )
        live.update((user_id, found) for found in await session.scalars(statement))
    for record in records:
        if (record.user_id, record.source_conversation_id) not in live:
            record.source_conversation_id = None


async def insert_memories(records: list[MemoryRecord]) -> list[MemoryRecord]:
    """Bulk-insert new memory rows and return them with ids populated."""
    if not records:
        return []
    async with memory_session() as session:
        await _clear_gone_sources(session, records)
        session.add_all(records)
        await session.commit()
    return records


async def count_live_memories(user_id: str) -> int:
    """Count live facts (latest, not forgotten, not expired) for plan-cap checks."""
    async with memory_session() as session:
        result = await session.execute(
            select(func.count()).select_from(_active_memories_query(user_id).subquery())
        )
        return typing_cast("int", result.scalar_one())


async def get_memory(memory_id: str, user_id: str) -> MemoryRecord | None:
    """Fetch one memory by id, scoped to its owner."""
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryRecord).where(
                MemoryRecord.id == uuid.UUID(memory_id),
                MemoryRecord.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()


async def get_chain(memory_id: str, user_id: str) -> list[MemoryRecord]:
    """Return every version in a memory's supersession chain, newest first.

    Resolves the chain root (a chain head has root_id IS NULL; later
    versions point at it) then fetches all rows sharing that root, including
    superseded ones. Empty when the memory does not exist for this user.
    """
    head = await get_memory(memory_id, user_id)
    if head is None:
        return []
    root = head.root_id or head.id
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryRecord)
            .where(
                MemoryRecord.user_id == user_id,
                (MemoryRecord.id == root) | (MemoryRecord.root_id == root),
            )
            .order_by(MemoryRecord.version.desc())
        )
        return list(result.scalars().all())


async def get_memories_by_ids(user_id: str, memory_ids: list[str]) -> list[MemoryRecord]:
    """Fetch multiple memories by id, scoped to their owner."""
    if not memory_ids:
        return []
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryRecord).where(
                MemoryRecord.id.in_([uuid.UUID(memory_id) for memory_id in memory_ids]),
                MemoryRecord.user_id == user_id,
            )
        )
        return list(result.scalars().all())


async def supersede_memory(
    old_id: str,
    user_id: str,
    new_record: MemoryRecord,
    relation_type: MemoryRelationType = MemoryRelationType.UPDATES,
) -> MemoryRecord | None:
    """Chain a new version onto a live memory, transactionally.

    Retires the old head with a guarded UPDATE, so of two writers racing on one
    head exactly one wins, then inserts new_record with lineage derived from it
    (version+1, parent, root, relation). Returns the new row, or None when the
    memory does not exist for this user or is no longer the live head.
    """
    old_uuid = uuid.UUID(old_id)
    async with memory_session() as session:
        retired = (
            await session.execute(
                update(MemoryRecord)
                .where(
                    MemoryRecord.id == old_uuid,
                    MemoryRecord.user_id == user_id,
                    MemoryRecord.is_latest.is_(True),
                )
                .values(is_latest=False)
                .returning(MemoryRecord.version, MemoryRecord.root_id)
            )
        ).one_or_none()
        if retired is None:
            return None

        new_record.user_id = user_id
        new_record.version = retired.version + 1
        new_record.parent_id = old_uuid
        new_record.root_id = retired.root_id or old_uuid
        new_record.relation_type = relation_type.value
        await _clear_gone_sources(session, [new_record])
        session.add(new_record)
        await session.commit()
    return new_record


async def reaffirm_memory(
    memory_id: str,
    user_id: str,
    *,
    mentioned_at: datetime,
    shelf_life: MemoryShelfLife,
    forget_after: datetime | None,
) -> None:
    """Restart a live memory's shelf life because the user just said it again.

    Only the same shelf life extends it, or a durable restatement of a state fact, which
    makes it durable: a fact repeated in passing must not make an agenda item permanent.
    """
    async with memory_session() as session:
        await session.execute(
            update(MemoryRecord)
            .where(
                MemoryRecord.id == uuid.UUID(memory_id),
                MemoryRecord.user_id == user_id,
                MemoryRecord.is_latest.is_(True),
                MemoryRecord.is_forgotten.is_(False),
                or_(
                    MemoryRecord.shelf_life == shelf_life.value,
                    literal(shelf_life is MemoryShelfLife.DURABLE)
                    & (MemoryRecord.shelf_life == MemoryShelfLife.STATE.value),
                ),
            )
            .values(
                mentioned_at=func.greatest(MemoryRecord.mentioned_at, mentioned_at),
                shelf_life=shelf_life.value,
                forget_after=(
                    func.greatest(MemoryRecord.forget_after, forget_after)
                    if forget_after is not None
                    else None
                ),
            )
        )
        await session.commit()


async def mark_forgotten(memory_id: str, user_id: str, reason: str) -> bool:
    """Soft-delete a memory. Returns False when it does not exist."""
    async with memory_session() as session:
        result = await session.execute(
            update(MemoryRecord)
            .where(
                MemoryRecord.id == uuid.UUID(memory_id),
                MemoryRecord.user_id == user_id,
            )
            .values(is_forgotten=True, forget_reason=reason[:FORGET_REASON_MAX_CHARS])
        )
        await session.commit()
        return rowcount(result) > 0


async def list_memories(
    user_id: str,
    page: int = 1,
    page_size: int = 20,
    category: str | None = None,
    include_subfolders: bool = False,
    include_superseded: bool = False,
) -> tuple[list[MemoryRecord], int]:
    """One page of a user's memories, newest first, with the total count.

    category matches the folder exactly (tree expansion shows only a
    folder's own memories); include_subfolders=True widens it to a
    prefix match over the whole subtree.
    """
    filters: list[ColumnElement[bool]] = [
        MemoryRecord.user_id == user_id,
        MemoryRecord.is_forgotten.is_(False),
        _not_expired_clause(),
    ]
    if not include_superseded:
        filters.append(MemoryRecord.is_latest.is_(True))
    if category:
        category_filter = MemoryRecord.category_path == category
        if include_subfolders:
            category_filter = category_filter | MemoryRecord.category_path.like(
                f"{escape_like(category)}/%", escape=LIKE_ESCAPE_CHAR
            )
        filters.append(category_filter)

    async with memory_session() as session:
        total = typing_cast(
            "int",
            (
                await session.execute(
                    select(func.count()).select_from(MemoryRecord).where(*filters)
                )
            ).scalar_one(),
        )
        result = await session.execute(
            select(MemoryRecord)
            .where(*filters)
            .order_by(MemoryRecord.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(result.scalars().all()), total


async def fts_search(user_id: str, query: str, limit: int) -> list[tuple[MemoryRecord, float]]:
    """Weighted full-text search over live memories, best match first.

    Uses websearch_to_tsquery so user-style queries (quoted phrases,
    -exclusions) work, ranked by ts_rank_cd over the weighted
    search_tsv column.
    """
    tsquery = func.websearch_to_tsquery("english", query)
    rank = typed_sql(func.ts_rank_cd(MemoryRecord.search_tsv, tsquery))
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryRecord, rank)
            .where(
                MemoryRecord.user_id == user_id,
                MemoryRecord.is_latest.is_(True),
                MemoryRecord.is_forgotten.is_(False),
                _not_expired_clause(),
                MemoryRecord.search_tsv.op("@@")(tsquery),
            )
            .order_by(rank.desc())
            .limit(limit)
        )
        return [(row[0], float(row[1])) for row in result.all()]


# as_uuid only shapes result rows; this type is used only to cast a bound array.
_UUID_ARRAY = ARRAY(UUID(as_uuid=True))  # pragma: no mutate — bind-only cast


async def fast_candidates(
    user_id: str,
    tokens: list[str],
    pinned_ids: list[str],
    limit: int,
    *,
    semantic_ids: list[str],
) -> list[tuple[MemoryRecord, float]]:
    """Live memories that are semantic hits, pinned, or share any token, in that order.

    Tokens OR-match (fts_search ANDs every term, so a chat turn matched nothing)
    and must be bare words (letters, marks, digits). Liveness is re-checked here, so neither a pin
    nor a held vector resurrects a forgotten, superseded or expired memory.
    """
    semantic_uuids = [uuid.UUID(memory_id) for memory_id in semantic_ids]
    semantic = MemoryRecord.id.in_(semantic_uuids)
    pinned = MemoryRecord.id.in_([uuid.UUID(memory_id) for memory_id in pinned_ids])
    matched = [semantic, pinned]
    rank: ColumnElement[float] = literal(0.0)
    if tokens:
        tsquery = func.to_tsquery("english", " | ".join(tokens))
        matched.append(MemoryRecord.search_tsv.op("@@")(tsquery))
        rank = typed_sql(func.ts_rank_cd(MemoryRecord.search_tsv, tsquery))
    semantic_first = (
        (
            func.array_position(cast(pg_array(semantic_uuids), _UUID_ARRAY), MemoryRecord.id)
            .asc()
            .nulls_last(),
        )
        if semantic_uuids
        else ()
    )
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryRecord, rank)
            .where(
                MemoryRecord.user_id == user_id,
                MemoryRecord.is_latest.is_(True),
                MemoryRecord.is_forgotten.is_(False),
                _not_expired_clause(),
                or_(*matched),
            )
            .order_by(*semantic_first, pinned.desc(), rank.desc(), MemoryRecord.importance.desc())
            .limit(limit)
        )
        return [(row[0], float(row[1])) for row in result.all()]


async def get_memories_for_entities(
    user_id: str,
    entity_ids: list[uuid.UUID],
    exclude_memory_ids: list[uuid.UUID],
    limit: int,
    *,
    kinds: list[str] | None = None,
    category_prefix: str | None = None,
) -> list[MemoryRecord]:
    """Live memories linked to any of the entities, most important first.

    Powers 1-hop graph expansion in recall: the entities on the top results
    pull in sibling memories that mention the same people/places/projects.
    kinds and category_prefix mirror the filters applied to the base
    results so siblings never bypass the caller's search scope.
    """
    if not entity_ids:
        return []
    query = (
        _active_memories_query(user_id)
        .join(MemoryEntityLink, MemoryEntityLink.memory_id == MemoryRecord.id)
        .where(MemoryEntityLink.entity_id.in_(entity_ids))
        .distinct()
        .order_by(MemoryRecord.importance.desc(), MemoryRecord.created_at.desc())
        .limit(limit)
    )
    if exclude_memory_ids:
        query = query.where(MemoryRecord.id.not_in(exclude_memory_ids))
    if kinds:
        query = query.where(MemoryRecord.kind.in_(kinds))
    if category_prefix:
        query = query.where(
            (MemoryRecord.category_path == category_prefix)
            | MemoryRecord.category_path.like(
                f"{escape_like(category_prefix)}/%", escape=LIKE_ESCAPE_CHAR
            )
        )
    async with memory_session() as session:
        result = await session.execute(query)
        return list(result.scalars().all())


async def get_folder_tree(user_id: str) -> list[tuple[str, int]]:
    """All category paths with live-memory counts, alphabetical."""
    async with memory_session() as session:
        result = await session.execute(
            _active_memories_query(user_id)
            .with_only_columns(MemoryRecord.category_path, func.count())
            .group_by(MemoryRecord.category_path)
            .order_by(MemoryRecord.category_path)
        )
        return [(path, count) for path, count in result.all()]


async def get_facts_for_consolidation(
    user_id: str,
    *,
    category_prefixes: list[str] | None = None,
    shelf_life: str | None = None,
    limit: int,
) -> list[MemoryRecord]:
    """Live memories feeding one core-document rewrite, newest first.

    category_prefixes match a folder exactly or as a subtree prefix ('work'
    covers 'work/gaia' too); shelf_life narrows to durable rows. Both filters
    are optional and AND-combined. An experience counts only when it defines the user.
    """
    query = _active_memories_query(user_id).where(
        (MemoryRecord.kind != MemoryKind.EXPERIENCE.value)
        | (MemoryRecord.importance >= CORE_EXPERIENCE_MIN_IMPORTANCE)
    )
    if shelf_life is not None:
        query = query.where(MemoryRecord.shelf_life == shelf_life)
    if category_prefixes is not None:
        if not category_prefixes:
            return []
        prefix_clauses = [
            (MemoryRecord.category_path == prefix)
            | MemoryRecord.category_path.like(f"{escape_like(prefix)}/%", escape=LIKE_ESCAPE_CHAR)
            for prefix in category_prefixes
        ]
        query = query.where(or_(*prefix_clauses))
    async with memory_session() as session:
        result = await session.execute(query.order_by(MemoryRecord.created_at.desc()).limit(limit))
        return list(result.scalars().all())


async def get_agenda_memories(user_id: str, limit: int) -> list[MemoryRecord]:
    """Live agenda rows, most important first then newest — what agenda.md renders."""
    async with memory_session() as session:
        result = await session.execute(
            _active_memories_query(user_id)
            .where(MemoryRecord.category_path == AGENDA_CATEGORY_PATH)
            .order_by(MemoryRecord.importance.desc(), MemoryRecord.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())


async def backfill_agenda_expiry() -> int:
    """Stamp forget_after on live agenda rows that never got one, returning the count.

    Legacy rows (stored durable, before the task shelf-life shipped) never
    expired; stamping created_at + AGENDA_ITEM_TTL_DAYS gives them the same
    window a new item gets, and overdue ones retire on the next sweep.
    """
    async with memory_session() as session:
        result = await session.execute(
            update(MemoryRecord)
            .where(
                MemoryRecord.is_forgotten.is_(False),
                MemoryRecord.category_path == AGENDA_CATEGORY_PATH,
                MemoryRecord.forget_after.is_(None),
            )
            .values(forget_after=MemoryRecord.created_at + timedelta(days=AGENDA_ITEM_TTL_DAYS))
        )
        await session.commit()
        return rowcount(result)


@dataclass(frozen=True)
class SweptMemory:
    """One row retired by the expiry sweep: its owner and its id."""

    user_id: str
    memory_id: str


async def sweep_expired_memories(user_id: str | None = None) -> list[SweptMemory]:
    """Forget every row whose forget_after has passed; returns the swept rows.

    Each row comes back as (owner, id) so the caller can repair those users'
    derived state and retire the matching vectors. user_id scopes the sweep
    for the repair script; the nightly task sweeps everyone.
    """
    due: list[ColumnElement[bool]] = [
        MemoryRecord.is_forgotten.is_(False),
        MemoryRecord.forget_after.is_not(None),
        MemoryRecord.forget_after <= datetime.now(UTC),
    ]
    if user_id is not None:
        due.append(MemoryRecord.user_id == user_id)
    swept: list[SweptMemory] = []
    while True:
        batch = (
            select(MemoryRecord.id)
            .where(*due)
            .order_by(MemoryRecord.forget_after)
            .limit(EXPIRY_SWEEP_BATCH_SIZE)
            .with_for_update(skip_locked=True)
        )
        async with memory_session() as session:
            result = await session.execute(
                update(MemoryRecord)
                .where(MemoryRecord.id.in_(batch.scalar_subquery()))
                .values(is_forgotten=True, forget_reason=_EXPIRY_FORGET_REASON)
                .returning(MemoryRecord.user_id, MemoryRecord.id)
            )
            await session.commit()
            rows = result.all()
        swept.extend(
            SweptMemory(user_id=owner, memory_id=str(memory_id)) for owner, memory_id in rows
        )
        if len(rows) < EXPIRY_SWEEP_BATCH_SIZE:
            return swept


async def get_all_live_memories(user_id: str) -> list[MemoryRecord]:
    """Every live memory, ordered by folder then newest first (projection feed)."""
    async with memory_session() as session:
        result = await session.execute(
            _active_memories_query(user_id).order_by(
                MemoryRecord.category_path, MemoryRecord.created_at.desc()
            )
        )
        return list(result.scalars().all())


async def get_recent_facts(user_id: str, limit: int = 10) -> list[str]:
    """Contents of the most recently stored live memories, newest first."""
    async with memory_session() as session:
        result = await session.execute(
            _active_memories_query(user_id)
            .with_only_columns(MemoryRecord.content)
            .order_by(MemoryRecord.created_at.desc())
            .limit(limit)
        )
        return [content for (content,) in result.all()]
