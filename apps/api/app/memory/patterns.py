"""Nightly: conclude what the user keeps doing from what they did.

"Ordered Thai on Friday" stored eight times answers what they ate on March 8, not where to
book dinner. The model proposes a pattern and the memories that show it, code requires enough of them,
a second call judges each one cold, and what was said always outranks what was concluded.
"""

from datetime import UTC, date, datetime, timedelta
import uuid

from app.constants.memory import (
    DEFAULT_MEMORY_IMPORTANCE,
    MEMORY_WRITE_LOCK_KEY,
    PATTERN_MIN_EVIDENCE,
    PATTERN_MIN_MEMORIES,
    PATTERNS_PER_RUN,
    STATE_FACT_TTL_DAYS,
    MemoryKind,
    MemoryRelationType,
    MemoryShelfLife,
    MemorySourceType,
    ReconcileOutcome,
)
from app.db import memory_patterns
from app.db.tables.memory import MemoryRecord
from app.db.vector import memory_vectors
from app.embeddings.engine import active_model, embed_batch
from app.memory import cap_counter, pg_store, vector_index
from app.memory.categories import clamp_category_path
from app.memory.context import invalidate_user_memory_caches
from app.memory.extraction import check_patterns, propose_patterns
from app.memory.locks import memory_lock
from app.memory.reconciliation import ReconciledFact, reconcile
from app.memory.schemas import ExtractedFact, LearnedPattern
from app.services.memory_fs import schedule_memory_vfs_sync


def _happened_on(source: MemoryRecord) -> date:
    return (source.occurred_start or source.mentioned_at).date()


def _evidence(pattern: LearnedPattern, sources: list[MemoryRecord]) -> list[MemoryRecord] | None:
    """Return the memories a proposed pattern cites, or None when they are too few, or one event."""
    cited = [
        sources[number - 1]
        for number in sorted(set(pattern.evidence))
        if 1 <= number <= len(sources)
    ]
    days = {_happened_on(source) for source in cited}
    return cited if len(days) >= PATTERN_MIN_EVIDENCE else None


def _as_fact(pattern: LearnedPattern) -> ExtractedFact:
    return ExtractedFact(
        content=pattern.statement,
        kind=MemoryKind.FACT,
        # Not durable: a habit that stops is not found again, and fades.
        shelf_life=MemoryShelfLife.STATE,
        category_path=clamp_category_path(pattern.category_path),
        importance=DEFAULT_MEMORY_IMPORTANCE,
    )


async def learn_patterns(user_id: str, user_name: str) -> int:
    """Look for patterns in what the user recorded; return how many were learned or seen again."""
    sources = await memory_patterns.get_pattern_sources(user_id)
    if len(sources) < PATTERN_MIN_MEMORIES:
        return 0
    proposed = await propose_patterns(
        # With the weekday: "on Fridays" cannot be seen in 2026-10-02.
        [f"{_happened_on(source):%a %Y-%m-%d}: {source.content}" for source in sources],
        user_id=user_id,
        user_name=user_name,
    )
    supported = [
        (pattern, cited)
        for pattern in proposed[:PATTERNS_PER_RUN]
        if (cited := _evidence(pattern, sources)) is not None
    ]
    if not supported:
        return 0
    passed = await check_patterns(
        [(pattern.statement, [row.content for row in cited]) for pattern, cited in supported],
        user_id=user_id,
    )
    shown = [
        (_as_fact(pattern), cited)
        for (pattern, cited), ok in zip(supported, passed, strict=True)
        if ok
    ]
    if not shown:
        return 0

    embeddings = await embed_batch([fact.content for fact, _ in shown])
    async with memory_lock(MEMORY_WRITE_LOCK_KEY.format(user_id=user_id)).hold():
        verdicts = await reconcile(user_id, [fact for fact, _ in shown], embeddings)
        kept = 0
        for verdict, (_, cited) in zip(verdicts, shown, strict=True):
            kept += await _keep(user_id, verdict, [source.id for source in cited])
    if kept:
        await invalidate_user_memory_caches(user_id)
        schedule_memory_vfs_sync(user_id)
    return kept


async def _keep(user_id: str, verdict: ReconciledFact, source_ids: list[uuid.UUID]) -> bool:
    """Store one pattern, or restart the one it repeats; False when the user already said it."""
    now = datetime.now(UTC)
    forget_after = now + timedelta(days=STATE_FACT_TTL_DAYS)
    target_id = verdict.target_memory_id
    target = await pg_store.get_memory(target_id, user_id) if target_id else None
    known = target is not None and target.relation_type == MemoryRelationType.DERIVES.value
    if verdict.outcome is ReconcileOutcome.DUPLICATE:
        if target is None or not known:
            return False
        await pg_store.reaffirm_memory(
            str(target.id),
            user_id,
            mentioned_at=now,
            shelf_life=MemoryShelfLife.STATE,
            forget_after=forget_after,
        )
        await memory_patterns.add_evidence(user_id, target.id, source_ids)
        return True
    # Anything else about a memory the user gave leaves that memory alone.
    if target_id is not None and known:
        await pg_store.mark_forgotten(target_id, user_id, "a newer pattern replaced it")

    fact = verdict.fact
    record = MemoryRecord(
        user_id=user_id,
        kind=fact.kind.value,
        shelf_life=fact.shelf_life.value,
        content=fact.content,
        category_path=fact.category_path,
        importance=fact.importance,
        relation_type=MemoryRelationType.DERIVES.value,
        forget_after=forget_after,
        source_type=MemorySourceType.CONVERSATION.value,
    )
    await pg_store.insert_memories([record])
    await memory_patterns.add_evidence(user_id, record.id, source_ids)
    await memory_vectors.upsert_memories(
        user_id, active_model().name, [(record.id, verdict.embedding)]
    )
    await vector_index.index_memories(user_id, [(record.id, record.content)])
    await cap_counter.adjust_live_count(user_id, 1)
    return True
