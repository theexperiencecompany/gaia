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
import math
import re

import numpy as np

from app.constants.memory import (
    INGEST_DB_CONCURRENCY,
    RECONCILE_CANDIDATES,
    REPEAT_CANDIDATES,
    EmbeddingModel,
    MemoryShelfLife,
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


async def drop_repeats(
    user_id: str, facts: list[ExtractedFact], embeddings: list[list[float]]
) -> tuple[list[ExtractedFact], list[list[float]]]:
    """Keep the first of the facts that say the same thing, for as long as any of them lasts.

    For facts extracted apart: neither the extractor nor the store has seen them side by side.
    Only a repeat goes. One list has no newer half, so a fact it "updates" is another fact.
    """
    if len(facts) < 2:
        return facts, embeddings
    vectors = np.asarray(embeddings)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    similarities = vectors @ vectors.T

    asked: list[int] = []
    pairs: list[tuple[ExtractedFact, list[SimilarMemory]]] = []
    for index, fact in enumerate(facts):
        closest = np.argsort(-similarities[index, :index])[:REPEAT_CANDIDATES]
        earlier = [
            SimilarMemory(
                id=str(other),
                content=facts[other].content,
                age_days=0,
                happened_on=facts[other].happened_on,
            )
            for other in closest.tolist()
            if similarities[index, other] >= active_model().same_item_similarity
        ]
        if earlier:
            asked.append(index)
            pairs.append((fact, earlier))
    if not pairs:
        return facts, embeddings

    batch = await reconcile_facts(pairs, user_id=user_id)
    kept = dict(enumerate(facts))
    said_by: dict[int, int] = {}
    for index, (fact, earlier), decision in zip(asked, pairs, batch.decisions, strict=True):
        target = decision.target_memory_id
        if decision.decision is not ReconcileOutcome.DUPLICATE or target not in {
            one.id for one in earlier
        }:
            continue
        first = said_by.get(int(target), int(target))
        said_by[index] = first
        del kept[index]
        if fact.shelf_life is MemoryShelfLife.DURABLE:
            kept[first] = kept[first].model_copy(update={"shelf_life": fact.shelf_life})
    return list(kept.values()), [embeddings[index] for index in kept]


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
    share = math.ceil(len(embeddings) / INGEST_DB_CONCURRENCY)
    shares = await asyncio.gather(
        *(
            memory_vectors.nearest_to_each(
                user_id, model, embeddings[start : start + share], RECONCILE_CANDIDATES
            )
            for start in range(0, len(embeddings), share)
        )
    )
    similar_lists = [similar for found in shares for similar in found]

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
    """Resolve the close-match band: exact-text duplicates cheaply, the rest via the LLM."""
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
