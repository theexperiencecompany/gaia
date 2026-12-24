"""Dedupe/supersession decisions for newly extracted facts.

Per fact: the nearest existing memories by vector split the work. A fact
with no neighbor above the reconcile threshold is NEW (no LLM). A fact whose
nearest neighbor is byte-identical text is a DUPLICATE (no LLM). Everything
else — including near-identical facts that differ only in a value (a changed
date, place, or number) — goes to one batched reconcile LLM call, which is
the only thing allowed to decide UPDATES vs EXTENDS vs DUPLICATE. Similarity
alone never auto-drops a fact, so an update is never silently lost.
"""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
import re

from app.constants.memory import (
    RECONCILE_CANDIDATES,
    EmbeddingModel,
    ReconcileOutcome,
)
from app.db.tables.memory import MemoryRecord
from app.db.vector import memory_vectors
from app.embeddings.engine import active_model
from app.memory import pg_store
from app.memory.extraction import SimilarMemory, reconcile_facts
from app.memory.schemas import ExtractedFact

_WHITESPACE = re.compile(r"\s+")


def _normalize(content: str) -> str:
    """Casefold, collapse whitespace, and strip outer punctuation for matching."""
    return _WHITESPACE.sub(" ", content.strip().casefold()).strip(" .!?,;:")


@dataclass
class ReconciledFact:
    """An extracted fact with its verdict against the existing store."""

    fact: ExtractedFact
    embedding: list[float]
    outcome: ReconcileOutcome
    target_memory_id: str | None = None


async def reconcile(
    user_id: str,
    facts: list[ExtractedFact],
    embeddings: list[list[float]],
    *,
    stated_at: datetime | None = None,
) -> list[ReconciledFact]:
    """Decide NEW/UPDATES/EXTENDS/DUPLICATE for each fact, in input order.

    stated_at (default now) is when the user said it: an old conversation replayed late
    never overrides what they have said since.
    """
    if not facts:
        return []
    stated_at = stated_at or datetime.now(UTC)

    model = active_model().name
    similar_lists = await asyncio.gather(
        *(
            memory_vectors.nearest_memories(user_id, model, embedding, RECONCILE_CANDIDATES)
            for embedding in embeddings
        )
    )

    results: list[ReconciledFact | None] = [None] * len(facts)
    ambiguous: list[tuple[int, list[tuple[str, float]]]] = []
    seen: set[str] = set()
    for index, similar in enumerate(similar_lists):
        normalized = _normalize(facts[index].content)
        if normalized in seen:
            # The store cannot show this one yet: its twin is earlier in this same batch.
            results[index] = ReconciledFact(
                fact=facts[index], embedding=embeddings[index], outcome=ReconcileOutcome.DUPLICATE
            )
            continue
        seen.add(normalized)
        if similar and similar[0][1] >= active_model().reconcile_similarity:
            ambiguous.append((index, similar))
        else:
            results[index] = ReconciledFact(
                fact=facts[index], embedding=embeddings[index], outcome=ReconcileOutcome.NEW
            )

    if ambiguous:
        decided = await _reconcile_ambiguous(
            user_id, facts, embeddings, ambiguous, stated_at=stated_at
        )
        for index, reconciled in decided.items():
            results[index] = reconciled

    return [reconciled for reconciled in results if reconciled is not None]


def _live_candidates(
    fact: ExtractedFact,
    similar: list[tuple[str, float]],
    rows: dict[str, MemoryRecord],
    *,
    model: EmbeddingModel,
    now: datetime,
) -> tuple[list[SimilarMemory], str | None]:
    """Return the live neighbors a fact reconciles against, and the one it duplicates word for word."""
    candidates: list[SimilarMemory] = []
    exact_target: str | None = None
    normalized_fact = _normalize(fact.content)
    for memory_id, similarity in similar:
        row = rows.get(memory_id)
        if row is None or similarity < model.reconcile_similarity:
            continue
        # A flag can flip between the vector query and this row read, so liveness
        # is re-checked on the hydrated row (mirrors the read path): a
        # superseded/forgotten/expired row must never absorb a new fact.
        if not row.is_latest or row.is_forgotten:
            continue
        if row.forget_after is not None and row.forget_after <= now:
            continue
        # Byte-identical text at high similarity collapses without the LLM.
        if (
            exact_target is None
            and similarity >= model.duplicate_similarity
            and _normalize(row.content) == normalized_fact
        ):
            exact_target = memory_id
        candidates.append(
            SimilarMemory(
                id=memory_id, content=row.content, age_days=max((now - row.created_at).days, 0)
            )
        )
    return candidates, exact_target


async def _reconcile_ambiguous(
    user_id: str,
    facts: list[ExtractedFact],
    embeddings: list[list[float]],
    ambiguous: list[tuple[int, list[tuple[str, float]]]],
    *,
    stated_at: datetime,
) -> dict[int, ReconciledFact]:
    """Resolve the close-match band: exact-text duplicates cheaply, the rest via one LLM call."""
    model = active_model()
    candidate_ids = list(
        {
            memory_id
            for _, similar in ambiguous
            for memory_id, similarity in similar
            if similarity >= model.reconcile_similarity
        }
    )
    candidate_rows = {
        str(row.id): row for row in await pg_store.get_memories_by_ids(user_id, candidate_ids)
    }
    now = datetime.now(UTC)

    decided: dict[int, ReconciledFact] = {}
    pairs: list[tuple[ExtractedFact, list[SimilarMemory]]] = []
    llm_fact_indexes: list[int] = []
    allowed_ids_per_pair: list[set[str]] = []

    for index, similar in ambiguous:
        candidates, exact_target = _live_candidates(
            facts[index], similar, candidate_rows, model=model, now=now
        )
        if exact_target is not None:
            decided[index] = ReconciledFact(
                fact=facts[index],
                embedding=embeddings[index],
                outcome=ReconcileOutcome.DUPLICATE,
                target_memory_id=exact_target,
            )
            continue

        # Every neighbor hydrated to a dead or missing row: nothing live to
        # reconcile against, so the fact is NEW without an LLM call.
        if not candidates:
            decided[index] = ReconciledFact(
                fact=facts[index], embedding=embeddings[index], outcome=ReconcileOutcome.NEW
            )
            continue

        pairs.append((facts[index], candidates))
        llm_fact_indexes.append(index)
        allowed_ids_per_pair.append({candidate.id for candidate in candidates})

    if not pairs:
        return decided

    batch = await reconcile_facts(pairs, user_id=user_id)
    for pair_index, decision in enumerate(batch.decisions):
        fact_index = llm_fact_indexes[pair_index]
        outcome = decision.decision
        target = decision.target_memory_id
        # An LLM target outside the candidate set is hallucinated — fall back to NEW.
        if outcome is not ReconcileOutcome.NEW and target not in allowed_ids_per_pair[pair_index]:
            outcome, target = ReconcileOutcome.NEW, None
        elif (
            outcome is ReconcileOutcome.UPDATES
            and target is not None
            and candidate_rows[target].mentioned_at > stated_at
        ):
            # The store already holds what replaced this, so it is history, not news.
            outcome, target = ReconcileOutcome.DUPLICATE, None
        decided[fact_index] = ReconciledFact(
            fact=facts[fact_index],
            embedding=embeddings[fact_index],
            outcome=outcome,
            target_memory_id=target,
        )
    return decided
