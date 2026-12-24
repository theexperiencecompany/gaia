"""Storage of learned patterns: what they are concluded from, and what is left when that goes."""

from datetime import UTC, datetime, timedelta
import uuid

from sqlalchemy import ColumnElement, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import aliased

from app.constants.memory import (
    AGENDA_CATEGORY_PATH,
    PATTERN_LOOKBACK_DAYS,
    PATTERN_MIN_EVIDENCE,
    PATTERN_MIN_MEMORIES,
    PATTERN_SOURCE_LIMIT,
    MemoryRelationType,
)
from app.db.tables.memory import MemoryEvidence, MemoryRecord
from app.memory.pg_store._session import memory_session
from app.memory.pg_store.memories import (
    DUPLICATE_FORGET_REASON,
    EXPIRY_FORGET_REASON,
    SweptMemory,
    _active_memories_query,
    _not_expired_clause,
)

_UNSUPPORTED_FORGET_REASON = "its evidence was forgotten"
#: Why a source can be gone without the user having taken it back.
_STILL_HAPPENED = (EXPIRY_FORGET_REASON, DUPLICATE_FORGET_REASON)


def _observed() -> list[ColumnElement[bool]]:
    """Return the filters for what the user did or said themselves, recently enough to be a habit."""
    oldest = datetime.now(UTC) - timedelta(days=PATTERN_LOOKBACK_DAYS)
    return [
        MemoryRecord.relation_type.is_distinct_from(MemoryRelationType.DERIVES.value),
        MemoryRecord.category_path != AGENDA_CATEGORY_PATH,
        MemoryRecord.mentioned_at > oldest,  # pragma: no mutate — none is from the very instant
    ]


async def users_with_new_memories(since: datetime, limit: int) -> list[str]:
    """Users who recorded something since then and have enough to see a pattern in, busiest first."""
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryRecord.user_id)
            .where(
                MemoryRecord.is_latest.is_(True),
                MemoryRecord.is_forgotten.is_(False),
                _not_expired_clause(),
                *_observed(),
            )
            .group_by(MemoryRecord.user_id)
            .having(func.count() >= PATTERN_MIN_MEMORIES, func.max(MemoryRecord.created_at) > since)
            .order_by(func.count().desc())
            .limit(limit)
        )
        return list(result.scalars())


async def get_pattern_sources(user_id: str) -> list[MemoryRecord]:
    """Return what a user's patterns can be concluded from, oldest first."""
    async with memory_session() as session:
        result = await session.execute(
            _active_memories_query(user_id)
            .where(*_observed())
            .order_by(MemoryRecord.mentioned_at.desc())
            .limit(PATTERN_SOURCE_LIMIT)
        )
        return list(reversed(result.scalars().all()))


async def add_evidence(user_id: str, pattern_id: uuid.UUID, source_ids: list[uuid.UUID]) -> None:
    """Record what a pattern was concluded from, keeping what earlier nights recorded."""
    async with memory_session() as session:
        await session.execute(
            pg_insert(MemoryEvidence)
            .values(
                [
                    {"pattern_id": pattern_id, "source_id": source_id, "user_id": user_id}
                    for source_id in source_ids
                ]
            )
            .on_conflict_do_nothing()
        )
        await session.commit()


async def forget_unsupported_patterns(user_id: str | None = None) -> list[SweptMemory]:
    """Forget each pattern left with too few sources the user has not forgotten; return them.

    A superseded or expired source still counts: it happened. A forgotten one must not
    live on in a conclusion drawn from it.
    """
    source = aliased(MemoryRecord)
    still_supporting = (
        select(func.count())
        .select_from(MemoryEvidence)
        .join(source, source.id == MemoryEvidence.source_id)
        .where(
            MemoryEvidence.pattern_id == MemoryRecord.id,
            source.is_forgotten.is_(False) | source.forget_reason.in_(_STILL_HAPPENED),
        )
        .correlate(MemoryRecord)
        .scalar_subquery()
    )
    # Inlined: Postgres uses the patterns' partial index only when it can read the value.
    derives = MemoryRelationType.DERIVES.value
    derived = literal(derives, literal_execute=True)  # pragma: no mutate — same rows matched
    statement = (
        update(MemoryRecord)
        .where(
            MemoryRecord.relation_type == derived,
            MemoryRecord.is_forgotten.is_(False),
            still_supporting < PATTERN_MIN_EVIDENCE,
        )
        .values(is_forgotten=True, forget_reason=_UNSUPPORTED_FORGET_REASON)
        .returning(MemoryRecord.user_id, MemoryRecord.id)
    )
    if user_id is not None:
        statement = statement.where(MemoryRecord.user_id == user_id)
    async with memory_session() as session:
        result = await session.execute(statement)
        await session.commit()
        return [
            SweptMemory(user_id=owner, memory_id=str(memory_id))
            for owner, memory_id in result.all()
        ]
