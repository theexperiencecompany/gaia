"""Unit tests for app.memory.reconciliation — dedupe/supersession verdicts.

Vector similarity, Postgres hydration and the reconcile LLM are mocked seams;
the similarity banding, exact-duplicate collapse and candidate liveness
filtering under test are real.
"""

import dataclasses
from datetime import UTC, date, datetime, timedelta
from typing import Never
from unittest.mock import AsyncMock, patch
import uuid

import pytest

from app.constants.memory import (
    INGEST_DB_CONCURRENCY,
    RECONCILE_CANDIDATES,
    REPEAT_CANDIDATES,
    MemoryKind,
    MemoryShelfLife,
    ReconcileOutcome,
)
from app.db.tables.memory import MemoryRecord
from app.db.vector import memory_vectors
from app.embeddings.engine import active_model
from app.memory import reconciliation
from app.memory.extraction import SimilarMemory
from app.memory.schemas import ExtractedFact, ReconcileBatchResult, ReconcileDecision
from tests.helpers import clock_at, last_await

USER = "user-1"
EMBEDDING = [0.1, 0.2]


NOW = datetime(2026, 8, 27, tzinfo=UTC)


def make_fact(content: str = "sam likes green tea") -> ExtractedFact:
    return ExtractedFact(
        content=content,
        kind=MemoryKind.FACT,
        shelf_life=MemoryShelfLife.DURABLE,
        category_path="preferences",
        importance=0.5,
        entities=[],
        edges=[],
    )


def make_row(
    content: str = "sam likes green tea",
    *,
    is_latest: bool = True,
    is_forgotten: bool = False,
    forget_after: datetime | None = None,
) -> MemoryRecord:
    """Build a detached candidate row — no session, no DB."""
    return MemoryRecord(
        id=uuid.uuid4(),
        user_id=USER,
        kind="fact",
        content=content,
        category_path="preferences",
        importance=0.5,
        version=1,
        is_latest=is_latest,
        is_forgotten=is_forgotten,
        forget_after=forget_after,
        mentioned_at=NOW,
        created_at=NOW - timedelta(days=2),
        updated_at=NOW,
        source_type="conversation",
    )


def _nothing_near(
    _user: str, _model: str, queries: list[list[float]], _n: int
) -> list[list[Never]]:
    return [[] for _ in queries]


NOTHING_NEAR = AsyncMock(side_effect=_nothing_near)


async def _reconcile_one(
    fact: ExtractedFact,
    row: MemoryRecord,
    *,
    similarity: float = 0.99,
    llm: AsyncMock | None = None,
) -> tuple[list[reconciliation.ReconciledFact], AsyncMock]:
    """Run reconcile for one fact whose only vector hit hydrates to row."""
    llm_mock = llm if llm is not None else AsyncMock(return_value=ReconcileBatchResult())
    with (
        patch.object(
            memory_vectors,
            "nearest_to_each",
            AsyncMock(return_value=[[(row, similarity)]]),
        ),
        patch.object(reconciliation, "reconcile_facts", llm_mock),
        # The rows' expiry is relative to NOW; read against the real clock, a
        # "live for 30 days" row expired on 2026-09-26 and the suite went red.
        patch.object(reconciliation, "datetime", wraps=datetime) as clock,
    ):
        clock.now.return_value = NOW
        results = await reconciliation.reconcile(USER, [fact], [EMBEDDING])
    return results, llm_mock


@pytest.mark.unit
class TestNeighbourLookup:
    async def test_each_fact_is_looked_up_for_its_own_user_model_and_vector(self) -> None:
        nearest = AsyncMock(return_value=[[]])
        with patch.object(memory_vectors, "nearest_to_each", nearest):
            await reconciliation.reconcile(USER, [make_fact()], [EMBEDDING])

        nearest.assert_awaited_once_with(
            USER, active_model().name, [EMBEDDING], RECONCILE_CANDIDATES
        )

    async def test_a_fact_with_no_neighbours_is_new(self) -> None:
        with patch.object(memory_vectors, "nearest_to_each", NOTHING_NEAR):
            (reconciled,) = await reconciliation.reconcile(USER, [make_fact()], [EMBEDDING])

        assert reconciled.outcome is ReconcileOutcome.NEW

    @pytest.mark.parametrize(
        ("offset", "judged"), [(0.0, True), (-0.001, False)], ids=["at", "under"]
    )
    async def test_only_a_neighbour_at_the_reconcile_floor_or_closer_is_judged(
        self, offset: float, judged: bool
    ) -> None:
        row = make_row("sam lives in berlin")
        llm = AsyncMock(
            return_value=ReconcileBatchResult(
                decisions=[ReconcileDecision(new_fact_index=0, decision=ReconcileOutcome.NEW)]
            )
        )

        (result,), _ = await _reconcile_one(
            make_fact("sam moved to lisbon"),
            row,
            similarity=active_model().reconcile_similarity + offset,
            llm=llm,
        )

        assert result.outcome is ReconcileOutcome.NEW
        assert llm.await_count == int(judged)

    @pytest.mark.parametrize(
        ("offset", "expected"),
        [(0.0, ReconcileOutcome.DUPLICATE), (-0.001, ReconcileOutcome.NEW)],
        ids=["at", "under"],
    )
    async def test_identical_text_collapses_without_the_model_from_the_duplicate_floor(
        self, offset: float, expected: ReconcileOutcome
    ) -> None:
        row = make_row("Sam likes green tea.")
        llm = AsyncMock(
            return_value=ReconcileBatchResult(
                decisions=[ReconcileDecision(new_fact_index=0, decision=ReconcileOutcome.NEW)]
            )
        )

        (result,), _ = await _reconcile_one(
            make_fact("sam likes green tea"),
            row,
            similarity=active_model().duplicate_similarity + offset,
            llm=llm,
        )

        assert result.outcome is expected
        assert result.target_memory_id == (
            str(row.id) if expected is ReconcileOutcome.DUPLICATE else None
        )

    async def test_the_model_sees_only_close_neighbours_with_their_age(self) -> None:
        near, far, future = make_row("near"), make_row("far"), make_row("future")
        future.created_at = NOW + timedelta(days=3)
        floor = active_model().reconcile_similarity
        llm = AsyncMock(
            return_value=ReconcileBatchResult(
                decisions=[ReconcileDecision(new_fact_index=0, decision=ReconcileOutcome.NEW)]
            )
        )
        with (
            patch.object(
                memory_vectors,
                "nearest_to_each",
                AsyncMock(return_value=[[(near, floor), (future, floor), (far, floor - 0.01)]]),
            ),
            patch.object(reconciliation, "reconcile_facts", llm),
            patch.object(reconciliation, "datetime", wraps=datetime) as clock,
        ):
            clock.now.return_value = NOW
            await reconciliation.reconcile(USER, [make_fact("new")], [EMBEDDING])

        ((_, shown),) = last_await(llm).args[0]
        assert shown == [
            SimilarMemory(id=str(near.id), content="near", age_days=2),
            SimilarMemory(id=str(future.id), content="future", age_days=0),
        ]

    async def test_a_target_the_model_was_not_shown_is_stored_as_new(self) -> None:
        llm = AsyncMock(
            return_value=ReconcileBatchResult(
                decisions=[
                    ReconcileDecision(
                        new_fact_index=0,
                        decision=ReconcileOutcome.UPDATES,
                        target_memory_id=str(uuid.uuid4()),
                    )
                ]
            )
        )

        (result,), _ = await _reconcile_one(make_fact("new"), make_row("old"), llm=llm)

        assert (result.outcome, result.target_memory_id) == (ReconcileOutcome.NEW, None)


def _dinner(day: int) -> ExtractedFact:
    return make_fact("sam ordered thai food").model_copy(
        update={"kind": MemoryKind.EXPERIENCE, "occurred_start": datetime(2026, 8, day, tzinfo=UTC)}
    )


def _stored_dinner(day: int) -> MemoryRecord:
    row = make_row("Sam ordered Thai food.")
    row.kind, row.occurred_start = MemoryKind.EXPERIENCE, datetime(2026, 8, day, tzinfo=UTC)
    return row


@pytest.mark.unit
class TestTheSameThingOnAnotherDay:
    """Three Fridays of Thai food are three dinners; stored as one, no habit is ever seen."""

    async def test_the_same_words_about_another_day_are_judged_with_both_days(self) -> None:
        llm = AsyncMock(
            return_value=ReconcileBatchResult(
                decisions=[ReconcileDecision(new_fact_index=0, decision=ReconcileOutcome.NEW)]
            )
        )
        (result,), _ = await _reconcile_one(_dinner(21), _stored_dinner(14), llm=llm)

        assert result.outcome is ReconcileOutcome.NEW
        ((fact, (shown,)),) = last_await(llm).args[0]
        assert (fact.happened_on, shown.happened_on) == (date(2026, 8, 21), date(2026, 8, 14))

    async def test_the_same_words_about_the_same_day_are_a_repeat(self) -> None:
        llm = AsyncMock()
        (result,), _ = await _reconcile_one(_dinner(14), _stored_dinner(14), llm=llm)

        assert result.outcome is ReconcileOutcome.DUPLICATE
        llm.assert_not_awaited()

    async def test_two_days_told_in_one_message_are_both_kept(self) -> None:
        with patch.object(memory_vectors, "nearest_to_each", NOTHING_NEAR):
            results = await reconciliation.reconcile(
                USER, [_dinner(14), _dinner(21), _dinner(21)], [EMBEDDING] * 3
            )

        assert [result.outcome for result in results] == [
            ReconcileOutcome.NEW,
            ReconcileOutcome.NEW,
            ReconcileOutcome.DUPLICATE,
        ]


@pytest.mark.unit
class TestWhatTheStoreCannotShow:
    """Cases the vector search alone gets wrong: a twin in the same batch, and an old statement."""

    @pytest.mark.regression
    async def test_the_same_fact_twice_in_one_batch_is_kept_once(self) -> None:
        """Neither copy is in the store yet, so both came back NEW and both were stored."""
        facts = [
            make_fact("Sam lives in Goa."),
            make_fact("sam lives in goa"),
            make_fact("Sam has a dog."),
        ]
        with patch.object(memory_vectors, "nearest_to_each", NOTHING_NEAR):
            results = await reconciliation.reconcile(USER, facts, [EMBEDDING, [0.2], EMBEDDING])

        assert [result.outcome for result in results] == [
            ReconcileOutcome.NEW,
            ReconcileOutcome.DUPLICATE,
            ReconcileOutcome.NEW,
        ]
        assert results[1].target_memory_id is None
        assert (results[1].fact, results[1].embedding) == (facts[1], [0.2])

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("stated_at", "decision", "expected"),
        [
            (NOW - timedelta(days=90), ReconcileOutcome.UPDATES, ReconcileOutcome.DUPLICATE),
            (NOW, ReconcileOutcome.UPDATES, ReconcileOutcome.UPDATES),
            (NOW - timedelta(days=90), ReconcileOutcome.EXTENDS, ReconcileOutcome.EXTENDS),
        ],
    )
    async def test_an_older_statement_never_replaces_a_newer_one(
        self, stated_at: datetime, decision: ReconcileOutcome, expected: ReconcileOutcome
    ) -> None:
        """Replaying an old chat put the user back in the city they had since left."""
        row = make_row("Sam lives in Goa.")
        verdict = ReconcileDecision(
            new_fact_index=0, decision=decision, target_memory_id=str(row.id)
        )
        with (
            patch.object(memory_vectors, "nearest_to_each", AsyncMock(return_value=[[(row, 0.9)]])),
            patch.object(
                reconciliation,
                "reconcile_facts",
                AsyncMock(return_value=ReconcileBatchResult(decisions=[verdict])),
            ),
        ):
            (result,) = await reconciliation.reconcile(
                USER, [make_fact("Sam lives in Pune.")], [EMBEDDING], stated_at=stated_at
            )

        assert result.outcome is expected
        assert result.target_memory_id == (
            None if expected is ReconcileOutcome.DUPLICATE else str(row.id)
        )

    async def test_said_now_unless_told_otherwise_and_judged_for_this_user(self) -> None:
        row = make_row("Sam lives in Goa.")
        verdict = ReconcileDecision(
            new_fact_index=0,
            decision=ReconcileOutcome.UPDATES,
            target_memory_id=str(row.id),
        )
        judge = AsyncMock(return_value=ReconcileBatchResult(decisions=[verdict]))
        with (
            patch.object(memory_vectors, "nearest_to_each", AsyncMock(return_value=[[(row, 0.9)]])),
            patch.object(reconciliation, "reconcile_facts", judge),
            patch.object(reconciliation, "datetime", clock_at(NOW)),
        ):
            (result,) = await reconciliation.reconcile(USER, [make_fact("In Pune.")], [EMBEDDING])

        assert result.outcome is ReconcileOutcome.UPDATES
        assert last_await(judge).kwargs == {"user_id": USER}

    async def test_a_missing_verdict_is_an_error_not_a_guess(self) -> None:
        row = make_row("Sam lives in Goa.")
        with pytest.raises(ValueError, match="zip"):
            await _reconcile_one(make_fact("Sam lives in Pune."), row, similarity=0.9)


@pytest.mark.unit
async def test_a_long_batch_is_looked_up_on_a_few_connections_and_keeps_its_order() -> None:
    row = make_row("sam likes green tea")
    vectors = [[float(number), 1.0] for number in range(10)]

    async def nearest(
        _user: str, _model: str, queries: list[list[float]], _n: int
    ) -> list[list[tuple[MemoryRecord, float]]]:
        return [[(row, 0.99)] if query == vectors[7] else [] for query in queries]

    lookup = AsyncMock(side_effect=nearest)
    facts = [make_fact(f"fact {number}") for number in range(7)]
    facts += [make_fact(), make_fact("fact 8"), make_fact("fact 9")]
    with patch.object(memory_vectors, "nearest_to_each", lookup):
        results = await reconciliation.reconcile(USER, facts, vectors)

    assert lookup.await_count == INGEST_DB_CONCURRENCY
    assert [result.fact for result in results] == facts
    assert [
        number
        for number, result in enumerate(results)
        if result.outcome is ReconcileOutcome.DUPLICATE
    ] == [7]


def _verdicts(*decisions: tuple[ReconcileOutcome, str | None]) -> AsyncMock:
    return AsyncMock(
        return_value=ReconcileBatchResult(
            decisions=[
                ReconcileDecision(new_fact_index=index, decision=outcome, target_memory_id=target)
                for index, (outcome, target) in enumerate(decisions)
            ]
        )
    )


@pytest.mark.unit
class TestDropRepeats:
    """Facts read apart: "lives in Alfama" and "lives in the Alfama district" are one memory."""

    async def test_only_a_repeat_of_a_fact_it_was_shown_is_dropped(self) -> None:
        facts = [make_fact(f"fact {number}") for number in range(5)]
        vectors = [[1.0, number / 100] for number in range(5)]
        judge = _verdicts(
            (ReconcileOutcome.DUPLICATE, "0"),
            (ReconcileOutcome.UPDATES, "0"),
            (ReconcileOutcome.EXTENDS, "0"),
            (ReconcileOutcome.DUPLICATE, "99"),
        )
        with patch.object(reconciliation, "reconcile_facts", judge):
            kept, kept_vectors = await reconciliation.drop_repeats(USER, facts, vectors)

        assert kept == [facts[0], facts[2], facts[3], facts[4]]
        assert kept_vectors == [vectors[0], vectors[2], vectors[3], vectors[4]]
        assert last_await(judge).kwargs == {"user_id": USER}

    async def test_a_fact_is_shown_its_closest_earlier_ones_whatever_their_length(self) -> None:
        dinner = _dinner(14)
        facts = [make_fact(f"fact {number}") for number in range(REPEAT_CANDIDATES)]
        facts += [dinner, make_fact("last")]
        # The first is the furthest from the last; the vectors are not unit length.
        vectors = [[3.0, 3.0 - number * 0.3] for number in range(len(facts) - 1)] + [[5.0, 0.0]]
        judge = _verdicts(*[(ReconcileOutcome.NEW, None)] * (len(facts) - 1))
        with patch.object(reconciliation, "reconcile_facts", judge):
            kept, _ = await reconciliation.drop_repeats(USER, facts, vectors)

        assert kept == facts
        fact, shown = last_await(judge).args[0][-1]
        assert fact == facts[-1]
        assert [one.id for one in shown] == [
            str(number) for number in range(REPEAT_CANDIDATES, 0, -1)
        ]
        assert shown[0] == SimilarMemory(
            id=str(REPEAT_CANDIDATES),
            content=dinner.content,
            age_days=0,
            happened_on=date(2026, 8, 14),
        )

    @pytest.mark.parametrize(
        ("offset", "asked"), [(0.001, True), (-0.001, False)], ids=["over", "under"]
    )
    async def test_facts_too_far_apart_are_never_judged(self, offset: float, asked: bool) -> None:
        similarity = active_model().same_item_similarity + offset
        vectors = [[1.0, 0.0], [similarity, (1 - similarity**2) ** 0.5]]
        judge = _verdicts((ReconcileOutcome.NEW, None))
        with patch.object(reconciliation, "reconcile_facts", judge):
            kept, _ = await reconciliation.drop_repeats(
                USER, [make_fact("one"), make_fact("two")], vectors
            )

        assert len(kept) == 2
        assert judge.await_count == asked

    async def test_facts_exactly_at_the_floor_are_judged(self) -> None:
        judge = _verdicts((ReconcileOutcome.DUPLICATE, "0"))
        model = dataclasses.replace(active_model(), same_item_similarity=1.0)
        with (
            patch.object(reconciliation, "reconcile_facts", judge),
            patch.object(reconciliation, "active_model", return_value=model),
        ):
            kept, _ = await reconciliation.drop_repeats(
                USER, [make_fact("one"), make_fact("two")], [[1.0, 0.0], [1.0, 0.0]]
            )

        assert [fact.content for fact in kept] == ["one"]

    async def test_a_lasting_repeat_makes_the_first_telling_last_through_a_dropped_one(
        self,
    ) -> None:
        passing = {"shelf_life": MemoryShelfLife.STATE}
        facts = [
            make_fact("one").model_copy(update=passing),
            make_fact("two").model_copy(update=passing),
            make_fact("three"),
            make_fact("other").model_copy(update=passing),
            make_fact("four").model_copy(update=passing),
        ]
        judge = _verdicts(
            (ReconcileOutcome.DUPLICATE, "0"),
            (ReconcileOutcome.DUPLICATE, "1"),
            (ReconcileOutcome.NEW, None),
            (ReconcileOutcome.DUPLICATE, "0"),
        )
        with patch.object(reconciliation, "reconcile_facts", judge):
            kept, _ = await reconciliation.drop_repeats(USER, facts, [[1.0, 0.0]] * 5)

        assert [(fact.content, fact.shelf_life) for fact in kept] == [
            ("one", MemoryShelfLife.DURABLE),
            ("other", MemoryShelfLife.STATE),
        ]

    async def test_a_missing_verdict_is_an_error_not_a_guess(self) -> None:
        with (
            patch.object(reconciliation, "reconcile_facts", _verdicts()),
            pytest.raises(ValueError, match="zip"),
        ):
            await reconciliation.drop_repeats(
                USER, [make_fact("one"), make_fact("two")], [[1.0, 0.0]] * 2
            )

    @pytest.mark.parametrize("count", [0, 1])
    async def test_a_lone_fact_has_nothing_to_repeat(self, count: int) -> None:
        facts, vectors = [make_fact()] * count, [EMBEDDING] * count
        assert await reconciliation.drop_repeats(USER, facts, vectors) == (facts, vectors)
