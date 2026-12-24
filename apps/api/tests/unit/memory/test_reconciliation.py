"""Unit tests for app.memory.reconciliation — dedupe/supersession verdicts.

Vector similarity, Postgres hydration and the reconcile LLM are mocked seams;
the similarity banding, exact-duplicate collapse and candidate liveness
filtering under test are real.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch
import uuid

from freezegun import freeze_time as _freeze_time
import pytest

from app.constants.memory import (
    RECONCILE_CANDIDATES,
    MemoryKind,
    MemoryShelfLife,
    ReconcileOutcome,
)
from app.db.tables.memory import MemoryRecord
from app.db.vector import memory_vectors
from app.embeddings.engine import active_model
from app.memory import pg_store, reconciliation
from app.memory.extraction import SimilarMemory
from app.memory.schemas import ExtractedFact, ReconcileBatchResult, ReconcileDecision

USER = "user-1"
EMBEDDING = [0.1, 0.2]


def freeze_time(*args, **kwargs):
    """Freeze time while skipping transformers, whose lazy attributes trip the module-restore walk."""
    kwargs.setdefault("ignore", ["transformers"])
    return _freeze_time(*args, **kwargs)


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
            "nearest_memories",
            AsyncMock(return_value=[(str(row.id), similarity)]),
        ),
        patch.object(pg_store, "get_memories_by_ids", AsyncMock(return_value=[row])),
        patch.object(reconciliation, "reconcile_facts", llm_mock),
        # The rows' expiry is relative to NOW; read against the real clock, a
        # "live for 30 days" row expired on 2026-09-26 and the suite went red.
        patch.object(reconciliation, "datetime", wraps=datetime) as clock,
    ):
        clock.now.return_value = NOW
        results = await reconciliation.reconcile(USER, [fact], [EMBEDDING])
    return results, llm_mock


@pytest.mark.unit
class TestCandidateLiveness:
    """A dead row hydrated from a lagging pgvector match must never absorb a fact.

    pgvector metadata can lag Postgres by one flag update (the expiry sweep, a
    supersession, a forget), so a candidate that looks live in pgvector can
    hydrate to a dead row. Matching against it swallows an identical
    restatement as DUPLICATE forever.
    """

    async def test_forgotten_candidate_yields_new_not_duplicate(self) -> None:
        fact = make_fact()
        row = make_row(content=fact.content, is_forgotten=True)

        results, llm = await _reconcile_one(fact, row)

        (reconciled,) = results
        assert reconciled.outcome is ReconcileOutcome.NEW
        assert reconciled.target_memory_id is None
        # The NEW verdict must carry the fact and its embedding through
        # unchanged — ingestion stores exactly what is on the ReconciledFact.
        assert reconciled.fact is fact
        assert reconciled.embedding is EMBEDDING
        llm.assert_not_awaited()

    async def test_expired_candidate_yields_new_not_duplicate(self) -> None:
        fact = make_fact()
        row = make_row(content=fact.content, forget_after=NOW - timedelta(days=1))

        with freeze_time(NOW):
            results, llm = await _reconcile_one(fact, row)

        (reconciled,) = results
        assert reconciled.outcome is ReconcileOutcome.NEW
        assert reconciled.target_memory_id is None
        llm.assert_not_awaited()

    async def test_superseded_candidate_yields_new_not_duplicate(self) -> None:
        fact = make_fact()
        row = make_row(content=fact.content, is_latest=False)

        results, llm = await _reconcile_one(fact, row)

        (reconciled,) = results
        assert reconciled.outcome is ReconcileOutcome.NEW
        assert reconciled.target_memory_id is None
        llm.assert_not_awaited()

    async def test_live_identical_candidate_still_collapses_to_duplicate(self) -> None:
        """The liveness filter must not be over-broad: a genuinely live exact match still collapses."""
        fact = make_fact()
        row = make_row(content=fact.content, forget_after=NOW + timedelta(days=30))

        with freeze_time(NOW):
            results, llm = await _reconcile_one(fact, row)

        (reconciled,) = results
        assert reconciled.outcome is ReconcileOutcome.DUPLICATE
        assert reconciled.target_memory_id == str(row.id)
        llm.assert_not_awaited()

    async def test_live_differing_candidate_still_reaches_the_llm(self) -> None:
        fact = make_fact("sam moved to lisbon")
        row = make_row(content="sam lives in berlin")
        llm = AsyncMock(
            return_value=ReconcileBatchResult(
                decisions=[
                    ReconcileDecision(
                        new_fact_index=0,
                        decision=ReconcileOutcome.UPDATES,
                        target_memory_id=str(row.id),
                    )
                ]
            )
        )

        results, llm = await _reconcile_one(fact, row, llm=llm)

        (reconciled,) = results
        assert reconciled.outcome is ReconcileOutcome.UPDATES
        assert reconciled.target_memory_id == str(row.id)
        llm.assert_awaited_once()

    async def test_candidate_expiring_exactly_now_is_already_dead(self) -> None:
        """forget_after == now is the deletion boundary; expiry must stop absorbing restatements at once."""
        fact = make_fact()
        row = make_row(content=fact.content, forget_after=NOW)

        with freeze_time(NOW):
            results, llm = await _reconcile_one(fact, row)

        (reconciled,) = results
        assert reconciled.outcome is ReconcileOutcome.NEW
        assert reconciled.target_memory_id is None
        llm.assert_not_awaited()

    @pytest.mark.parametrize(
        "dead_row",
        [
            make_row(is_forgotten=True),
            make_row(forget_after=NOW - timedelta(days=1)),
        ],
        ids=["forgotten", "expired"],
    )
    async def test_a_dead_first_neighbor_does_not_mask_a_live_duplicate(
        self, dead_row: MemoryRecord
    ) -> None:
        """Skipping a dead neighbor must continue the scan so a live duplicate behind it still collapses."""
        fact = make_fact()
        live = make_row(content=fact.content)
        llm = AsyncMock(return_value=ReconcileBatchResult())
        with (
            patch.object(
                memory_vectors,
                "nearest_memories",
                AsyncMock(return_value=[(str(dead_row.id), 0.99), (str(live.id), 0.98)]),
            ),
            patch.object(
                pg_store,
                "get_memories_by_ids",
                AsyncMock(return_value=[dead_row, live]),
            ),
            patch.object(reconciliation, "reconcile_facts", llm),
        ):
            results = await reconciliation.reconcile(USER, [fact], [EMBEDDING])

        (reconciled,) = results
        assert reconciled.outcome is ReconcileOutcome.DUPLICATE
        assert reconciled.target_memory_id == str(live.id)
        llm.assert_not_awaited()

    async def test_a_dead_shortcut_new_does_not_stop_reconciliation_of_later_facts(self) -> None:
        """The all-neighbors-dead NEW shortcut settles one fact only; later facts still get their own verdicts."""
        first, second = make_fact("sam plays chess"), make_fact("sam likes green tea")
        dead = make_row(content=first.content, is_forgotten=True)
        live = make_row(content=second.content)
        embeddings = [[0.1, 0.2], [0.3, 0.4]]
        llm = AsyncMock(return_value=ReconcileBatchResult())
        with (
            patch.object(
                memory_vectors,
                "nearest_memories",
                AsyncMock(
                    side_effect=[[(str(dead.id), 0.99)], [(str(live.id), 0.99)]],
                ),
            ),
            patch.object(
                pg_store,
                "get_memories_by_ids",
                AsyncMock(return_value=[dead, live]),
            ),
            patch.object(reconciliation, "reconcile_facts", llm),
        ):
            results = await reconciliation.reconcile(USER, [first, second], embeddings)

        assert len(results) == 2
        assert results[0].outcome is ReconcileOutcome.NEW
        assert results[1].outcome is ReconcileOutcome.DUPLICATE
        assert results[1].target_memory_id == str(live.id)
        llm.assert_not_awaited()


@pytest.mark.unit
class TestNeighbourLookup:
    async def test_each_fact_is_looked_up_for_its_own_user_model_and_vector(self) -> None:
        nearest = AsyncMock(return_value=[])
        with patch.object(memory_vectors, "nearest_memories", nearest):
            await reconciliation.reconcile(USER, [make_fact()], [EMBEDDING])

        nearest.assert_awaited_once_with(USER, active_model().name, EMBEDDING, RECONCILE_CANDIDATES)

    async def test_a_fact_with_no_neighbours_is_new(self) -> None:
        with patch.object(memory_vectors, "nearest_memories", AsyncMock(return_value=[])):
            (reconciled,) = await reconciliation.reconcile(USER, [make_fact()], [EMBEDDING])

        assert reconciled.outcome is ReconcileOutcome.NEW

    async def test_a_neighbour_exactly_at_the_reconcile_floor_is_hydrated_and_judged(self) -> None:
        row = make_row("sam lives in berlin")
        floor = active_model().reconcile_similarity
        hydrate = AsyncMock(return_value=[row])
        with (
            patch.object(
                memory_vectors, "nearest_memories", AsyncMock(return_value=[(str(row.id), floor)])
            ),
            patch.object(pg_store, "get_memories_by_ids", hydrate),
            patch.object(
                reconciliation,
                "reconcile_facts",
                AsyncMock(return_value=ReconcileBatchResult()),
            ),
        ):
            await reconciliation.reconcile(USER, [make_fact("sam moved to lisbon")], [EMBEDDING])

        hydrate.assert_awaited_once_with(USER, [str(row.id)])

    async def test_a_neighbour_just_under_the_floor_is_new_without_hydration(self) -> None:
        row = make_row("sam lives in berlin")
        hydrate = AsyncMock(return_value=[row])
        below = active_model().reconcile_similarity - 0.001
        with (
            patch.object(
                memory_vectors, "nearest_memories", AsyncMock(return_value=[(str(row.id), below)])
            ),
            patch.object(pg_store, "get_memories_by_ids", hydrate),
        ):
            (reconciled,) = await reconciliation.reconcile(USER, [make_fact()], [EMBEDDING])

        assert reconciled.outcome is ReconcileOutcome.NEW
        hydrate.assert_not_awaited()


@pytest.mark.unit
class TestLiveCandidates:
    def _call(
        self,
        fact: ExtractedFact,
        similar: list[tuple[str, float]],
        rows: dict[str, MemoryRecord],
    ) -> tuple[list[SimilarMemory], str | None]:
        return reconciliation._live_candidates(fact, similar, rows, model=active_model(), now=NOW)

    def test_a_neighbour_with_no_hydrated_row_is_skipped_and_the_scan_goes_on(self) -> None:
        live = make_row("sam lives in berlin")
        floor = active_model().reconcile_similarity

        candidates, exact = self._call(
            make_fact("sam moved to lisbon"),
            [("missing", floor + 0.1), (str(live.id), floor + 0.1)],
            {str(live.id): live},
        )

        assert [candidate.id for candidate in candidates] == [str(live.id)]
        assert exact is None

    def test_a_neighbour_under_the_floor_is_skipped_even_with_a_row(self) -> None:
        low, live = make_row("sam plays chess"), make_row("sam lives in berlin")
        floor = active_model().reconcile_similarity

        candidates, _ = self._call(
            make_fact("sam moved to lisbon"),
            [(str(low.id), floor - 0.01), (str(live.id), floor + 0.1)],
            {str(low.id): low, str(live.id): live},
        )

        assert [candidate.id for candidate in candidates] == [str(live.id)]

    def test_a_neighbour_exactly_at_the_floor_is_kept(self) -> None:
        row = make_row("sam lives in berlin")

        candidates, _ = self._call(
            make_fact("sam moved to lisbon"),
            [(str(row.id), active_model().reconcile_similarity)],
            {str(row.id): row},
        )

        assert [candidate.id for candidate in candidates] == [str(row.id)]

    def test_identical_text_exactly_at_the_duplicate_threshold_collapses(self) -> None:
        row = make_row("sam likes green tea")

        _, exact = self._call(
            make_fact("sam likes green tea"),
            [(str(row.id), active_model().duplicate_similarity)],
            {str(row.id): row},
        )

        assert exact == str(row.id)

    def test_identical_text_just_under_the_duplicate_threshold_does_not_collapse(self) -> None:
        row = make_row("sam likes green tea")

        _, exact = self._call(
            make_fact("sam likes green tea"),
            [(str(row.id), active_model().duplicate_similarity - 0.001)],
            {str(row.id): row},
        )

        assert exact is None

    def test_a_row_created_after_now_is_zero_days_old(self) -> None:
        row = make_row("sam lives in berlin")
        row.created_at = NOW + timedelta(days=3)

        (candidate,), _ = self._call(
            make_fact("sam moved to lisbon"),
            [(str(row.id), active_model().reconcile_similarity)],
            {str(row.id): row},
        )

        assert candidate.age_days == 0


@pytest.mark.unit
class TestWhatTheStoreCannotShow:
    """Cases the vector search alone gets wrong: a twin in the same batch, and an old statement."""

    @pytest.mark.regression
    async def test_the_same_fact_twice_in_one_batch_is_kept_once(self) -> None:
        """Neither copy is in the store yet, so both came back NEW and both were stored."""
        facts = [make_fact("Sam lives in Goa."), make_fact("sam lives in goa")]
        with patch.object(memory_vectors, "nearest_memories", AsyncMock(return_value=[])):
            results = await reconciliation.reconcile(USER, facts, [EMBEDDING, EMBEDDING])

        assert [result.outcome for result in results] == [
            ReconcileOutcome.NEW,
            ReconcileOutcome.DUPLICATE,
        ]
        assert results[1].target_memory_id is None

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
            patch.object(
                memory_vectors, "nearest_memories", AsyncMock(return_value=[(str(row.id), 0.9)])
            ),
            patch.object(pg_store, "get_memories_by_ids", AsyncMock(return_value=[row])),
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
