"""What the nightly sweep tidies on real Postgres: identical memories, and agenda items past their day."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from tests.contracts.postgres.conftest import MakeUser

from app.constants.memory import (
    AGENDA_CATEGORY_PATH,
    AGENDA_OVERDUE_GRACE_DAYS,
    MemoryKind,
    MemoryShelfLife,
    MemorySourceType,
)
from app.db.tables.memory import MemoryRecord
from app.memory.pg_store._session import memory_session
from app.memory.pg_store.memories import (
    expire_overdue_agenda,
    get_agenda_memories,
    insert_memories,
    merge_identical_memories,
)

USER = "507f1f77bcf86cd799439011"
OTHER = "507f1f77bcf86cd799439012"
NOW = datetime.now(UTC).replace(microsecond=0)
LATER = NOW + timedelta(days=30)


def _memory(content: str, *, user_id: str = USER, **fields: object) -> MemoryRecord:
    values: dict[str, object] = {
        "user_id": user_id,
        "kind": MemoryKind.FACT.value,
        "shelf_life": MemoryShelfLife.DURABLE.value,
        "content": content,
        "category_path": "general",
        "source_type": MemorySourceType.CONVERSATION.value,
    }
    return MemoryRecord(**(values | fields))


async def _stored() -> dict[str, tuple[bool, str | None]]:
    async with memory_session() as session:
        rows = await session.scalars(select(MemoryRecord))
        return {str(row.id): (row.is_forgotten, row.forget_reason) for row in rows}


async def test_identical_memories_keep_only_the_one_that_lives_longest(make_user: MakeUser) -> None:
    await make_user(USER)
    await make_user(OTHER)
    expiring, lasting, reworded, different, someone_elses = await insert_memories(
        [
            _memory("Sam lives in Goa.", forget_after=LATER, created_at=NOW - timedelta(days=9)),
            _memory("Sam lives in Goa."),
            _memory("sam lives in goa"),
            _memory("Sam lives in Pune."),
            _memory("Sam lives in Goa.", user_id=OTHER),
        ]
    )

    merged = await merge_identical_memories()

    assert {(row.user_id, row.memory_id) for row in merged} == {
        (USER, str(expiring.id)),
        (USER, str(reworded.id)),
    }
    kept, gone = (False, None), (True, "duplicate")
    assert await _stored() == {
        str(expiring.id): gone,
        str(lasting.id): kept,
        str(reworded.id): gone,
        str(different.id): kept,
        str(someone_elses.id): kept,
    }
    assert await merge_identical_memories() == []


@pytest.mark.parametrize(
    "gone",
    [
        {"is_forgotten": True, "forget_reason": "user_deleted"},
        {"is_latest": False},
        {"shelf_life": MemoryShelfLife.STATE.value, "forget_after": NOW - timedelta(days=1)},
    ],
    ids=["forgotten", "replaced", "expired"],
)
async def test_a_live_memory_never_gives_way_to_a_copy_that_is_gone(
    make_user: MakeUser, gone: dict[str, object]
) -> None:
    await make_user(USER)
    dead = _memory("Sam lives in Goa", created_at=NOW - timedelta(days=9))
    for field, value in gone.items():
        setattr(dead, field, value)
    live = _memory("Sam lives in Goa", forget_after=NOW + timedelta(hours=1))
    await insert_memories([dead, live])

    assert await merge_identical_memories() == []

    stored = await _stored()
    assert stored[str(live.id)] == (False, None)
    assert stored[str(dead.id)] == (gone.get("is_forgotten", False), gone.get("forget_reason"))


async def test_of_copies_that_live_as_long_the_oldest_stays(make_user: MakeUser) -> None:
    await make_user(USER)
    _, oldest, _ = await insert_memories(
        [_memory("Sam lives in Goa", created_at=NOW - timedelta(days=days)) for days in (1, 9, 2)]
    )

    assert len(await merge_identical_memories()) == 2

    assert (await _stored())[str(oldest.id)] == (False, None)


async def test_only_the_marks_around_the_words_are_looked_past(make_user: MakeUser) -> None:
    await make_user(USER)
    await insert_memories([_memory("Sam uses X"), _memory("Sam uses")])
    assert await merge_identical_memories() == []

    await insert_memories([_memory(" Sam uses?!")])
    assert len(await merge_identical_memories()) == 1


async def test_the_same_words_about_another_day_are_another_event(make_user: MakeUser) -> None:
    await make_user(USER)
    await insert_memories(
        [
            _memory("Sam went for a run", occurred_start=day)
            for day in (NOW, NOW, NOW - timedelta(days=7))
        ]
    )

    assert len(await merge_identical_memories()) == 1


@pytest.mark.regression
async def test_an_agenda_item_expires_a_week_after_its_day_not_ninety_after_it_was_said(
    make_user: MakeUser,
) -> None:
    """182 of the 190 dated items on production were already past and still in every prompt."""
    await make_user(USER)
    day = NOW - timedelta(days=2)
    past, undated, ordinary = await insert_memories(
        [
            _memory(
                "Sam owes the lease",
                category_path=AGENDA_CATEGORY_PATH,
                occurred_start=day,
                forget_after=LATER,
            ),
            _memory(
                "Sam wants to learn Go", category_path=AGENDA_CATEGORY_PATH, forget_after=LATER
            ),
            _memory("Sam has 12 clients", occurred_start=day, forget_after=LATER),
        ]
    )

    assert await expire_overdue_agenda() == 1
    assert await expire_overdue_agenda() == 0

    async with memory_session() as session:
        rows = await session.scalars(select(MemoryRecord))
        assert {row.id: row.forget_after for row in rows} == {
            past.id: day + timedelta(days=AGENDA_OVERDUE_GRACE_DAYS),
            undated.id: LATER,
            ordinary.id: LATER,
        }


async def test_an_item_over_several_days_expires_after_its_last_and_a_forgotten_one_is_left(
    make_user: MakeUser,
) -> None:
    await make_user(USER)
    first, last = NOW - timedelta(days=5), NOW - timedelta(days=1)
    trip, dropped = await insert_memories(
        [
            _memory(
                content,
                category_path=AGENDA_CATEGORY_PATH,
                occurred_start=first,
                occurred_end=last,
                forget_after=LATER,
                is_forgotten=forgotten,
            )
            for content, forgotten in (("Sam is in Rome", False), ("Sam is in Oslo", True))
        ]
    )

    assert await expire_overdue_agenda() == 1

    async with memory_session() as session:
        rows = await session.scalars(select(MemoryRecord))
        assert {row.id: row.forget_after for row in rows} == {
            trip.id: last + timedelta(days=AGENDA_OVERDUE_GRACE_DAYS),
            dropped.id: LATER,
        }


async def test_the_agenda_reads_soonest_due_first_then_what_has_no_day(make_user: MakeUser) -> None:
    await make_user(USER)
    await insert_memories(
        [
            _memory("someday", category_path=AGENDA_CATEGORY_PATH, importance=0.9),
            _memory("next month", category_path=AGENDA_CATEGORY_PATH, occurred_start=LATER),
            _memory("today", category_path=AGENDA_CATEGORY_PATH, occurred_start=NOW),
        ]
    )

    rows = await get_agenda_memories(USER, limit=2)

    assert [row.content for row in rows] == ["today", "next month"]
