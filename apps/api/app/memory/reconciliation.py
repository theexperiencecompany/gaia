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
from datetime import UTC, date, datetime
import re

from app.constants.memory import (
    RECONCILE_CANDIDATES,
    EmbeddingModel,
    ReconcileOutcome,
)
from app.db.tables.memory import MemoryRecord
from app.db.vector import memory_vectors
from app.embeddings.engine import active_model
from app.memory.extraction import SimilarMemory, reconcile_facts
from app.memory.schemas import ExtractedFact, event_day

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
    ambiguous: list[tuple[int, list[tuple[MemoryRecord, float]]]] = []
    seen: set[tuple[str, date | None]] = set()
    for index, similar in enumerate(similar_lists):
        said = (_normalize(facts[index].content), facts[index].happened_on)
        if said in seen:
            # The store cannot show this one yet: its twin is earlier in this same batch.
            results[index] = ReconciledFact(
                fact=facts[index], embedding=embeddings[index], outcome=ReconcileOutcome.DUPLICATE
            )
            continue
        seen.add(said)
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


def _candidates(
    fact: ExtractedFact, similar: list[tuple[MemoryRecord, float]], *, model: EmbeddingModel
) -> tuple[dict[str, MemoryRecord], str | None]:
    """Return the close neighbors a fact reconciles against, and the one it repeats word for word."""
    close = {
        str(row.id): (row, similarity)
        for row, similarity in similar
        if similarity >= model.reconcile_similarity
    }
    normalized_fact = _normalize(fact.content)
    # Byte-identical text at high similarity collapses without the LLM, unless it is an
    # event on another day: "ordered Thai food" again is a second dinner.
    repeated = next(
        (
            memory_id
            for memory_id, (row, similarity) in close.items()
            if similarity >= model.duplicate_similarity
            and _normalize(row.content) == normalized_fact
            and event_day(row.kind, row.occurred_start) == fact.happened_on
        ),
        None,
    )
    return {memory_id: row for memory_id, (row, _) in close.items()}, repeated


async def _reconcile_ambiguous(
    user_id: str,
    facts: list[ExtractedFact],
    embeddings: list[list[float]],
    ambiguous: list[tuple[int, list[tuple[MemoryRecord, float]]]],
    *,
    stated_at: datetime,
) -> dict[int, ReconciledFact]:
    """Resolve the close-match band: exact-text duplicates cheaply, the rest via one LLM call."""
    model = active_model()
    now = datetime.now(UTC)

    decided: dict[int, ReconciledFact] = {}
    pairs: list[tuple[ExtractedFact, list[SimilarMemory]]] = []
    undecided: list[tuple[int, dict[str, MemoryRecord]]] = []

    for index, similar in ambiguous:
        candidates, repeated = _candidates(facts[index], similar, model=model)
        if repeated is not None:
            decided[index] = ReconciledFact(
                fact=facts[index],
                embedding=embeddings[index],
                outcome=ReconcileOutcome.DUPLICATE,
                target_memory_id=repeated,
            )
            continue
        undecided.append((index, candidates))
        pairs.append(
            (
                facts[index],
                [
                    SimilarMemory(
                        id=memory_id,
                        content=row.content,
                        age_days=max((now - row.created_at).days, 0),
                        happened_on=event_day(row.kind, row.occurred_start),
                    )
                    for memory_id, row in candidates.items()
                ],
            )
        )

    if not pairs:
        return decided

    batch = await reconcile_facts(pairs, user_id=user_id)
    for (fact_index, candidates), decision in zip(undecided, batch.decisions, strict=True):
        outcome = decision.decision
        target = decision.target_memory_id
        row = candidates.get(target) if target else None
        # An LLM target outside the candidate set is hallucinated — fall back to NEW.
        if outcome is not ReconcileOutcome.NEW and row is None:
            outcome, target = ReconcileOutcome.NEW, None
        elif (
            outcome is ReconcileOutcome.UPDATES and row is not None and row.mentioned_at > stated_at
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
