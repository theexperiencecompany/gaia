"""Where learned patterns come from and when they go, on real Postgres."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from tests.contracts.postgres.conftest import MakeUser

from app.constants.memory import (
    PATTERN_LOOKBACK_DAYS,
    PATTERN_MIN_MEMORIES,
    MemoryKind,
    MemoryRelationType,
    MemoryShelfLife,
    MemorySourceType,
)
from app.db.memory_patterns import (
    add_evidence,
    forget_unsupported_patterns,
    get_pattern_sources,
    users_with_new_memories,
)
from app.db.tables.memory import MemoryEvidence, MemoryRecord
from app.memory.pg_store import insert_memories, mark_forgotten
from app.memory.pg_store._session import memory_session

USER = "507f1f77bcf86cd799439011"
OTHER = "507f1f77bcf86cd799439012"
NOW = datetime.now(UTC)


def _memory(content: str, *, user_id: str = USER, **fields: object) -> MemoryRecord:
    values: dict[str, object] = {
        "user_id": user_id,
        "kind": MemoryKind.EXPERIENCE.value,
        "shelf_life": MemoryShelfLife.DURABLE.value,
        "content": content,
        "category_path": "food",
        "source_type": MemorySourceType.CONVERSATION.value,
    }
    return MemoryRecord(**(values | fields))


async def test_a_pattern_goes_once_the_user_forgets_too_much_of_its_evidence(
    make_user: MakeUser,
) -> None:
    await make_user(USER)
    *sources, pattern = await insert_memories(
        [
            *(_memory(f"Thai {n}") for n in range(4)),
            _memory("usually Thai", relation_type=MemoryRelationType.DERIVES.value),
        ]
    )
    await add_evidence(USER, pattern.id, [source.id for source in sources])
    await add_evidence(USER, pattern.id, [sources[0].id])

    await mark_forgotten(str(sources[0].id), USER, "user request")
    assert await forget_unsupported_patterns() == []

    # Expired and merged sources still happened; only a forgotten one is taken back.
    await mark_forgotten(str(sources[1].id), USER, "expired")
    await mark_forgotten(str(sources[2].id), USER, "duplicate")
    assert await forget_unsupported_patterns(USER) == []

    await mark_forgotten(str(sources[3].id), USER, "user request")
    assert await forget_unsupported_patterns(OTHER) == []
    assert [row.memory_id for row in await forget_unsupported_patterns(USER)] == [str(pattern.id)]


async def test_deleting_the_account_deletes_the_evidence(make_user: MakeUser) -> None:
    await make_user(USER)
    source, pattern = await insert_memories([_memory("a"), _memory("b")])
    await add_evidence(USER, pattern.id, [source.id])
    async with memory_session() as session:
        await session.delete(await session.get(MemoryRecord, source.id))
        await session.commit()
        assert await session.scalar(select(func.count()).select_from(MemoryEvidence)) == 0


async def test_sources_are_recent_things_the_user_said_oldest_first(make_user: MakeUser) -> None:
    await make_user(USER)
    await insert_memories(
        [
            _memory("newer", mentioned_at=NOW - timedelta(days=1)),
            _memory("older", mentioned_at=NOW - timedelta(days=9)),
            _memory("ancient", mentioned_at=NOW - timedelta(days=PATTERN_LOOKBACK_DAYS + 1)),
            _memory("a pattern", relation_type=MemoryRelationType.DERIVES.value),
            _memory("to do", category_path="agenda"),
        ]
    )
    assert [row.content for row in await get_pattern_sources(USER)] == ["older", "newer"]


async def test_only_users_with_enough_and_something_new_are_looked_at(make_user: MakeUser) -> None:
    await make_user(USER)
    await make_user(OTHER)
    await insert_memories([_memory(f"m{n}") for n in range(PATTERN_MIN_MEMORIES)])
    await insert_memories(
        [_memory(f"o{n}", user_id=OTHER) for n in range(PATTERN_MIN_MEMORIES - 1)]
    )

    assert await users_with_new_memories(NOW - timedelta(days=1), limit=5) == [USER]
    assert await users_with_new_memories(NOW + timedelta(days=1), limit=5) == []
