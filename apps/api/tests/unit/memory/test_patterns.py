"""When a proposed pattern is kept: enough separate days, and never over what the user said."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

import pytest

from app.constants.memory import (
    PATTERN_MIN_EVIDENCE,
    PATTERN_MIN_MEMORIES,
    PATTERNS_PER_RUN,
    MemoryRelationType,
    MemoryShelfLife,
    ReconcileOutcome,
)
from app.db.tables.memory import MemoryRecord
from app.memory import extraction, patterns
from app.memory.reconciliation import ReconciledFact
from app.memory.schemas import ExtractedFact, LearnedPattern, PatternCheck, PatternChecks
from tests.helpers import last_await

pytestmark = pytest.mark.unit

USER = "507f1f77bcf86cd799439011"
FRIDAY = datetime(2026, 10, 2, tzinfo=UTC)


def _source(day: int, content: str = "Sam ordered Thai") -> MemoryRecord:
    return MemoryRecord(id=uuid.uuid4(), content=content, mentioned_at=FRIDAY + timedelta(days=day))


def _pattern(evidence: list[int], statement: str = "Sam usually orders Thai.") -> LearnedPattern:
    return LearnedPattern(statement=statement, category_path="food", evidence=evidence)


class _Run:
    """One learn_patterns call with every store faked; reconcile answers with the given verdict."""

    def __init__(
        self,
        sources: list[MemoryRecord],
        proposed: list[LearnedPattern],
        *,
        outcome: ReconcileOutcome = ReconcileOutcome.NEW,
        target: MemoryRecord | None = None,
    ) -> None:
        self.store = MagicMock()
        self.store.get_pattern_sources = AsyncMock(return_value=sources)
        self.store.get_memory = AsyncMock(return_value=target)
        for name in ("reaffirm_memory", "add_evidence", "mark_forgotten"):
            setattr(self.store, name, AsyncMock())

        async def insert(records: list[MemoryRecord]) -> list[MemoryRecord]:
            for record in records:
                record.id = uuid.uuid4()
            return records

        self.store.insert_memories = AsyncMock(side_effect=insert)
        self.propose = AsyncMock(return_value=proposed)
        self.check = AsyncMock(side_effect=lambda shown, **_: [True for _ in shown])

        async def reconcile(
            _user: str, facts: list[ExtractedFact], embeddings: list[list[float]]
        ) -> list[ReconciledFact]:
            target_id = str(target.id) if target else None
            return [
                ReconciledFact(
                    fact=fact, embedding=vector, outcome=outcome, target_memory_id=target_id
                )
                for fact, vector in zip(facts, embeddings, strict=True)
            ]

        self.reconcile = reconcile

    async def __call__(self) -> int:
        lock = MagicMock()
        lock.hold.return_value.__aenter__ = AsyncMock(return_value=True)
        lock.hold.return_value.__aexit__ = AsyncMock(return_value=False)
        with patch.multiple(
            patterns,
            pg_store=self.store,
            memory_patterns=self.store,
            propose_patterns=self.propose,
            reconcile=self.reconcile,
            check_patterns=self.check,
            embed_batch=AsyncMock(side_effect=lambda texts: [[0.1] for _ in texts]),
            memory_lock=MagicMock(return_value=lock),
            memory_vectors=MagicMock(upsert_memories=AsyncMock()),
            vector_index=MagicMock(index_memories=AsyncMock()),
            invalidate_user_memory_caches=AsyncMock(),
            schedule_memory_vfs_sync=MagicMock(),
        ):
            return await patterns.learn_patterns(USER, "Sam")

    @property
    def stored(self) -> list[MemoryRecord]:
        return [row for call in self.store.insert_memories.await_args_list for row in call.args[0]]


WEEKLY = [_source(7 * week) for week in range(PATTERN_MIN_MEMORIES)]


async def test_a_pattern_is_stored_as_a_conclusion_that_fades_with_its_evidence() -> None:
    run = _Run(WEEKLY, [_pattern([1, 2, 3])])

    assert await run() == 1

    (row,) = run.stored
    assert row.content == "Sam usually orders Thai."
    assert row.relation_type == MemoryRelationType.DERIVES.value
    assert row.shelf_life == MemoryShelfLife.STATE.value
    assert row.forget_after is not None
    run.store.add_evidence.assert_awaited_once_with(
        USER, row.id, [source.id for source in WEEKLY[:3]]
    )


async def test_the_model_is_shown_the_weekday_of_each_memory() -> None:
    run = _Run(WEEKLY, [])
    await run()
    assert last_await(run.propose).args[0][0] == "Fri 2026-10-02: Sam ordered Thai"
    assert last_await(run.propose).kwargs == {"user_id": USER, "user_name": "Sam"}


async def test_the_day_it_happened_counts_not_the_day_it_was_told() -> None:
    told_at_once = [_source(90) for _ in range(PATTERN_MIN_MEMORIES)]
    for week, source in enumerate(told_at_once):
        source.occurred_start = FRIDAY + timedelta(days=7 * week)
    assert await _Run(told_at_once, [_pattern([1, 2, 3])])() == 1


@pytest.mark.parametrize(
    ("sources", "evidence"),
    [
        (WEEKLY, [1, 2]),
        (WEEKLY, [1, 1, 1]),
        (WEEKLY, [1, 2, 99]),
        (WEEKLY, [0, 1, 2]),
        ([_source(0), _source(0), *WEEKLY], [1, 2, 3]),
    ],
    ids=["two", "one three times", "a number past the end", "a zero", "one day"],
)
async def test_too_few_separate_days_is_not_a_pattern(
    sources: list[MemoryRecord], evidence: list[int]
) -> None:
    run = _Run(sources, [_pattern(evidence)])
    assert await run() == 0
    assert run.stored == []


async def test_a_user_with_little_recorded_costs_no_model_call() -> None:
    run = _Run(WEEKLY[:-1], [])
    assert await run() == 0
    run.propose.assert_not_awaited()


async def test_only_the_first_few_patterns_of_a_night_are_kept() -> None:
    proposed = [_pattern([1, 2, 3], f"pattern {n}") for n in range(PATTERNS_PER_RUN + 2)]
    assert await _Run(WEEKLY, proposed)() == PATTERNS_PER_RUN


async def test_a_pattern_seen_again_is_reaffirmed_with_its_new_evidence() -> None:
    known = MemoryRecord(id=uuid.uuid4(), relation_type=MemoryRelationType.DERIVES.value)
    run = _Run(WEEKLY, [_pattern([2, 3, 4])], outcome=ReconcileOutcome.DUPLICATE, target=known)

    assert await run() == 1

    assert run.stored == []
    assert run.store.reaffirm_memory.await_args.args == (str(known.id), USER)
    run.store.add_evidence.assert_awaited_once_with(
        USER, known.id, [source.id for source in WEEKLY[1:4]]
    )


async def test_a_changed_pattern_replaces_the_old_one() -> None:
    known = MemoryRecord(id=uuid.uuid4(), relation_type=MemoryRelationType.DERIVES.value)
    run = _Run(WEEKLY, [_pattern([1, 2, 3])], outcome=ReconcileOutcome.UPDATES, target=known)

    assert await run() == 1

    assert run.store.mark_forgotten.await_args.args[:2] == (str(known.id), USER)
    assert len(run.stored) == 1


@pytest.mark.parametrize(
    ("outcome", "stored"),
    [(ReconcileOutcome.DUPLICATE, 0), (ReconcileOutcome.UPDATES, 1), (ReconcileOutcome.EXTENDS, 1)],
)
async def test_what_the_user_said_is_never_touched_by_a_conclusion(
    outcome: ReconcileOutcome, stored: int
) -> None:
    said = MemoryRecord(id=uuid.uuid4(), relation_type=None)
    run = _Run(WEEKLY, [_pattern([1, 2, 3])], outcome=outcome, target=said)

    assert await run() == stored

    assert len(run.stored) == stored
    run.store.mark_forgotten.assert_not_awaited()
    run.store.reaffirm_memory.assert_not_awaited()


@pytest.mark.regression
async def test_a_pattern_the_second_reading_rejects_is_not_stored() -> None:
    """Told not to, the model still concluded "Sam experiences low mood on Fridays"."""
    run = _Run(WEEKLY, [_pattern([1, 2, 3], "low mood"), _pattern([4, 5, 6], "orders Thai")])
    run.check = AsyncMock(return_value=[False, True])

    assert await run() == 1

    assert [row.content for row in run.stored] == ["orders Thai"]
    run.store.add_evidence.assert_awaited_once_with(
        USER, run.stored[0].id, [source.id for source in WEEKLY[3:6]]
    )
    assert last_await(run.check).args[0][0] == ("low mood", ["Sam ordered Thai"] * 3)


@pytest.mark.parametrize(
    ("reply", "passed"),
    [
        (None, [False, False]),
        ([(False, True, True)], [False, False]),
        ([(False, True, True), (True, True, True)], [True, False]),
        ([(False, False, True), (False, True, False)], [False, False]),
    ],
    ids=["no reply", "one short", "private", "not the same thing, not useful"],
)
async def test_only_a_clean_reading_passes(
    reply: list[tuple[bool, bool, bool]] | None, passed: list[bool]
) -> None:
    checks = reply and PatternChecks(
        checks=[
            PatternCheck(private=private, same_thing=same, useful=useful)
            for private, same, useful in reply
        ]
    )
    with patch.object(extraction, "_invoke_structured", AsyncMock(return_value=checks)):
        assert await extraction.check_patterns([("a", ["x"]), ("b", ["y"])], user_id=USER) == passed


def test_the_evidence_bar_is_three() -> None:
    assert PATTERN_MIN_EVIDENCE == 3
