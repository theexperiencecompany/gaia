"""The memory write path: extract -> embed -> reconcile -> apply -> journal.

retain is the single ingestion pipeline, designed to run fire-and-forget
after a turn ends. It raises when extraction failed, so its caller keeps the
transcript for the next run. Every ingestion schedules
the hash-gated /workspace/memory projection sync and a debounced
core-document consolidation for the docs its changes touch.
"""

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date as date_type, datetime, timedelta
from difflib import SequenceMatcher
import hashlib
import time
from typing import TypedDict, Unpack, cast

from app.constants.memory import (
    AGENDA_CATEGORY_PATH,
    AGENDA_INJECTED_ITEM_CAP,
    AGENDA_ITEM_TTL_DAYS,
    AGENDA_OVERDUE_GRACE_DAYS,
    CATEGORY_PATH_MAX_DEPTH,
    DEFAULT_MEMORY_IMPORTANCE,
    EPISODE_ENTRY_DEDUPE_RATIO,
    EPISODE_ENTRY_TIME_FORMAT,
    FREE_MEMORY_CAP_COUNT_SAFETY_MARGIN,
    FREE_MEMORY_FACT_LIMIT,
    MEMORY_WRITE_LOCK_KEY,
    RECENT_FACTS_LIMIT,
    STATE_FACT_TTL_DAYS,
    TRANSCRIPT_CHUNK_MAX_CHARS,
    TRANSCRIPT_CHUNK_OVERLAP_CHARS,
    TRANSCRIPT_CHUNK_QUESTION_CHARS,
    TRANSCRIPT_CHUNKS_PER_INGEST_CAP,
    TRANSCRIPT_USER_CHUNK_MIN_CHARS,
    MemoryKind,
    MemoryRelationType,
    MemoryShelfLife,
    MemorySourceType,
    ReconcileOutcome,
)
from app.db.tables.memory import MemoryRecord
from app.db.vector import memory_vectors
from app.db.vector.memory_vectors import ConversationChunk
from app.embeddings.engine import active_model, embed_batch, embed_query
from app.memory import cap_counter, pg_store, vector_index
from app.memory.consolidation import infer_doc_types, render_agenda_document, schedule_consolidation
from app.memory.context import invalidate_user_memory_caches
from app.memory.extraction import (
    ExtractionContext,
    categorize_fact,
    extract_memories,
    summarize_episode_entries,
)
from app.memory.locks import memory_lock
from app.memory.management import forget_memory
from app.memory.mappers import row_to_entry
from app.memory.pg_store import EpisodeEntry
from app.memory.pg_store.episodes import entry_text, journal_entries
from app.memory.reconciliation import ReconciledFact, reconcile
from app.memory.schemas import ExtractedFact, ExtractedMemoryBatch
from app.memory.user_time import resolve_user_timezone
from app.models.memory_models import MemoryEntry
from app.models.payment_models import PlanType
from app.services.memory_fs import schedule_memory_vfs_sync
from app.services.payments.payment_service import payment_service
from shared.py.wide_events import MemoryContext, UserContext, log

_DEFAULT_USER_NAME = "the user"
_FALLBACK_CATEGORY_PATH = "general"
#: The transcript role that opens an exchange.
USER_ROLE = "user"


class TranscriptTurn(TypedDict):
    """One conversation turn as retain receives it: a speaker and a body.

    The shape every producer of messages builds and the one the extractor
    renders. Named here because retain keeps the looser list-of-dicts
    signature, so the indexer states the concrete shape where it reads it
    instead of guessing at keys.
    """

    role: str
    content: str


class MemoryLimitReachedError(Exception):
    """An explicit memory add was blocked by the live-fact cap for people without Pro.

    Raised only by retain_single (add_memory tool / POST endpoint) so the
    caller can surface an upgrade prompt. Passive ingestion never raises — it
    silently drops NEW facts at the cap (see retain).
    """

    def __init__(self, limit: int) -> None:
        self.limit = limit
        super().__init__(
            f"Memory limit without Pro reached ({limit} saved memories). "
            "Upgrade to Pro for unlimited memories."
        )


async def _free_cap_remaining(user_id: str, growth: int) -> int | None:
    """How many more live facts a FREE user may add, or None when uncapped (paid, or lookup failed open).

    growth is how many facts this call would add. Trusts the Redis live-count
    cache only when the remaining budget clearly exceeds growth; otherwise
    falls back to the authoritative Postgres COUNT (re-seeding the cache) so
    the hard cap stays exact.
    """
    try:
        plan = await payment_service.get_cached_plan_type(user_id)
    except Exception as e:
        log.warning(
            "Memory cap plan lookup failed (failing open)",
            error=str(e),
            error_type=type(e).__name__,
        )
        return None
    if plan != PlanType.FREE:
        return None

    cached = await cap_counter.get_cached_live_count(user_id)
    if cached is not None:
        remaining = max(0, FREE_MEMORY_FACT_LIMIT - cached)
        if remaining >= growth + FREE_MEMORY_CAP_COUNT_SAFETY_MARGIN:
            return remaining

    # Near the cap, a cache miss, or Redis down: the COUNT is authoritative and
    # exact. Re-seed the counter so subsequent turns stay on the hot path.
    live = await pg_store.count_live_memories(user_id)
    await cap_counter.set_cached_live_count(user_id, live)
    return max(0, FREE_MEMORY_FACT_LIMIT - live)


def _enforce_free_cap(
    reconciled: list[ReconciledFact], remaining: int
) -> tuple[list[ReconciledFact], int]:
    """Trim growth facts to remaining free slots, preserving order.

    Admits at most remaining NEW facts (the only outcome that grows the
    live set) in reconciliation order and drops the surplus; UPDATES, EXTENDS
    and DUPLICATEs pass through untouched since each supersedes or collapses
    into an existing row. Returns the kept facts and how many were dropped.
    """
    kept: list[ReconciledFact] = []
    admitted = dropped = 0
    for item in reconciled:
        if item.outcome is ReconcileOutcome.NEW:
            if admitted >= remaining:
                dropped += 1
                continue
            admitted += 1
        kept.append(item)
    return kept, dropped


@dataclass
class RetainResult:
    """Counts of what one ingestion run did."""

    facts_extracted: int = 0
    new: int = 0
    updated: int = 0
    extended: int = 0
    duplicates: int = 0
    entities_linked: int = 0
    edges_added: int = 0
    episode_entries: int = 0


@dataclass
class RetainedMemory:
    """One explicitly stored fact plus how reconciliation resolved it."""

    entry: MemoryEntry
    outcome: ReconcileOutcome


@dataclass
class _ApplyResult:
    """Rows written by _apply_reconciled plus graph counts."""

    inserted: list[tuple[MemoryRecord, ExtractedFact]]
    duplicates: int
    new: int
    updated: int
    extended: int
    entities_linked: int = 0
    edges_added: int = 0


# Reconcile outcomes that retire their target: both write a new version onto
# the chain and flip the old row out of the live set, differing only in the
# relation label (UPDATES: the world changed; EXTENDS: restated more fully).
_SUPERSESSION_RELATION: dict[ReconcileOutcome, MemoryRelationType] = {
    ReconcileOutcome.UPDATES: MemoryRelationType.UPDATES,
    ReconcileOutcome.EXTENDS: MemoryRelationType.EXTENDS,
}


_SHELF_LIFE_TTL_DAYS: dict[MemoryShelfLife, int] = {
    MemoryShelfLife.STATE: STATE_FACT_TTL_DAYS,
    MemoryShelfLife.TASK: AGENDA_ITEM_TTL_DAYS,
}


def _forget_after(
    shelf_life: MemoryShelfLife, since: datetime | None, due: datetime | None = None
) -> datetime | None:
    """When a row stops being live — derived from shelf life, never from the LLM.

    The extractor used to pick expiry dates itself and almost never did (19 of
    1,028 production rows carried one), so every count, balance and connection
    status it stored stayed live forever.
    """
    if shelf_life is MemoryShelfLife.TASK and due is not None:
        return due + timedelta(days=AGENDA_OVERDUE_GRACE_DAYS)
    ttl_days = _SHELF_LIFE_TTL_DAYS.get(shelf_life)
    if ttl_days is None:
        return None
    return (since or datetime.now(UTC)) + timedelta(days=ttl_days)


def _agenda_fact(item: str, due: datetime | None) -> ExtractedFact:
    """Build an agenda item as a memory row: a task-shelf-life fact in the agenda folder."""
    return ExtractedFact(
        content=item,
        occurred_start=due,
        kind=MemoryKind.FACT,
        shelf_life=MemoryShelfLife.TASK,
        category_path=AGENDA_CATEGORY_PATH,
        importance=DEFAULT_MEMORY_IMPORTANCE,
    )


def _route_by_shelf_life(batch: ExtractedMemoryBatch) -> tuple[ExtractedMemoryBatch, list[str]]:
    """Send every assertion to the store its shelf life says owns it.

    task becomes an agenda row (through the normal fact pipeline, not the old
    unreachable Redis side-channel); journal becomes a journal line. Also
    returns the agenda items this conversation CLOSED, to retire instead of insert.
    """
    facts: list[ExtractedFact] = []
    episode_entries = list(batch.episode_entries)
    agenda_items = [
        (update.item, update.due) for update in batch.agenda_updates if not update.resolved
    ]
    resolved = [update.item for update in batch.agenda_updates if update.resolved]

    for fact in batch.facts:
        match fact.shelf_life:
            case MemoryShelfLife.TASK:
                agenda_items.append((fact.content, fact.occurred_start))
            case MemoryShelfLife.JOURNAL:
                episode_entries.append(fact.content)
            case _:
                facts.append(fact)

    facts.extend(_agenda_fact(item, due) for item, due in agenda_items)
    return ExtractedMemoryBatch(facts=facts, episode_entries=episode_entries), resolved


async def _close_resolved_agenda_items(user_id: str, items: list[str]) -> int:
    """Retire the live agenda rows this conversation closed; returns how many.

    Matching is semantic, not textual: the extractor restates a commitment in
    its own words when it closes it, so the closure is embedded and matched the
    same way reconciliation matches a new fact against existing ones.
    """
    if not items:
        return 0
    embeddings = await embed_batch(items)
    closed = 0
    for item, embedding in zip(items, embeddings):
        similar = await memory_vectors.nearest_memories(user_id, active_model().name, embedding, 1)
        if not similar or similar[0][1] < active_model().same_item_similarity:
            continue
        row = similar[0][0]
        if row.category_path != AGENDA_CATEGORY_PATH:
            continue
        if await forget_memory(user_id, str(row.id), f"agenda item resolved: {item}"):
            closed += 1
    return closed


class RetainOptions(TypedDict, total=False):
    """Optional retain() inputs; now defaults to the current UTC time.

    conversation_id names the conversation the transcript is from: its facts point at it, and
    its verbatim chunks are stored under it. A transcript from no conversation (an email) keeps
    no verbatim chunks. new_from is the index of the first message no earlier call stored; those
    before it are only context for the extractor.
    """

    conversation_id: str | None
    new_from: int
    extraction_hints: str | None
    user_name: str | None
    now: datetime | None


@dataclass(frozen=True)
class _IngestContext:
    """What extraction is shown about the user's memory before it runs."""

    folder_tree: list[tuple[str, int]]
    recent_facts: list[str]
    local_now: datetime
    journaled_today: list[str]
    open_agenda: list[str]


async def _load_ingest_context(user_id: str, now: datetime) -> _IngestContext:
    """Read the folder tree, recent facts and today's journal on the user's wall clock."""
    folder_tree = await pg_store.get_folder_tree(user_id)
    recent_facts = await pg_store.get_recent_facts(user_id, limit=RECENT_FACTS_LIMIT)
    local_now = (await resolve_user_timezone(user_id)).localize(now)
    today_episode = await pg_store.get_episode(user_id, local_now.date())
    agenda = await pg_store.get_agenda_memories(user_id, limit=AGENDA_INJECTED_ITEM_CAP)
    return _IngestContext(
        folder_tree=folder_tree,
        recent_facts=recent_facts,
        local_now=local_now,
        journaled_today=[entry_text(entry) for entry in journal_entries(today_episode)],
        open_agenda=[row.content for row in agenda],
    )


async def _admit_under_free_cap(
    user_id: str, reconciled: list[ReconciledFact]
) -> list[ReconciledFact]:
    """Admit only as many NEW facts as the free plan has room for; paid plans pass through."""
    growth = sum(1 for item in reconciled if item.outcome is ReconcileOutcome.NEW)
    remaining = await _free_cap_remaining(user_id, growth)
    if remaining is None:
        return reconciled
    kept, dropped = _enforce_free_cap(reconciled, remaining)
    if dropped:
        log.info(
            "memory_cap_reached",
            event_name="memory_cap_reached",
            user_id=user_id,
            dropped=dropped,
            limit=FREE_MEMORY_FACT_LIMIT,
        )
    return kept


async def _refresh_agenda(user_id: str, resolved_agenda: list[str], applied: _ApplyResult) -> None:
    """Close the agenda items the batch resolved; re-render the agenda when anything on it changed."""
    closed = await _close_resolved_agenda_items(user_id, resolved_agenda)
    agenda_touched = closed > 0 or any(
        fact.shelf_life is MemoryShelfLife.TASK for _, fact in applied.inserted
    )
    if agenda_touched:
        await render_agenda_document(user_id)


async def retain(
    user_id: str,
    messages: list[dict[str, str]],
    *,
    source_type: MemorySourceType,
    **options: Unpack[RetainOptions],
) -> RetainResult:
    """Ingest a conversation transcript into long-term memory.

    now (default: current UTC) overrides the ingestion timestamp for
    relative-date resolution and the journal day, letting callers replay
    historical sessions. Journal days bucket on the user's wall clock, so a
    2am local chat files under the user's today, not UTC's.
    """
    timings: dict[str, int] = {}
    started = time.perf_counter()
    now = options.get("now") or datetime.now(UTC)
    conversation_id = options.get("conversation_id")

    # Set operation context up front so a mid-ingest failure still attributes
    # the wide event to a retain (the completion set below replaces this).
    log.set(
        user=UserContext(id=user_id),
        memory=MemoryContext(operation="retain", source_type=source_type.value),
    )

    context = await _load_ingest_context(user_id, now)
    local_now = context.local_now
    timings["context_ms"] = _elapsed_ms(started)

    if conversation_id is not None:
        # Before extraction, and whatever it finds: a turn that yields no fact is exactly the
        # one only the transcript can answer for.
        stage = time.perf_counter()
        await _store_conversation_chunks(
            user_id,
            # ``retain``'s signature stays ``list[dict[str, str]]`` because the same
            # list goes to the extractor; the turns are exactly ``TranscriptTurn``.
            cast(list[TranscriptTurn], messages[options.get("new_from", 0) :]),  # ty: ignore[disjoint-cast]  # each turn is a plain dict with exactly these keys
            conversation_id=conversation_id,
            local_now=local_now,
        )
        timings["chunks_ms"] = _elapsed_ms(stage)

    stage = time.perf_counter()
    batch = await extract_memories(
        messages,
        user_id=user_id,
        context=ExtractionContext(
            user_name=options.get("user_name") or _DEFAULT_USER_NAME,
            folder_tree=_format_folder_tree(context.folder_tree),
            recent_facts=context.recent_facts,
            journaled_today=context.journaled_today,
            open_agenda=context.open_agenda,
            extraction_hints=options.get("extraction_hints"),
            current_date=local_now,
        ),
    )
    timings["extract_ms"] = _elapsed_ms(stage)

    if source_type is MemorySourceType.EMAIL:
        # A mailbox is an inbound queue, not the user's agenda or journal;
        # email ingestion contributes durable facts about the user only.
        batch.episode_entries = []
        batch.agenda_updates = []

    batch, resolved_agenda = _route_by_shelf_life(batch)

    result = RetainResult(facts_extracted=len(batch.facts))
    if not batch.facts and not batch.episode_entries and not resolved_agenda:
        log.set(
            memory=MemoryContext(
                operation="retain",
                source_type=source_type.value,
                facts_extracted=0,
                result_count=0,
                success=True,
            )
        )
        return result

    stage = time.perf_counter()
    embeddings = await embed_batch([fact.content for fact in batch.facts])
    timings["embed_ms"] = _elapsed_ms(stage)

    async with memory_lock(MEMORY_WRITE_LOCK_KEY.format(user_id=user_id)).hold():
        stage = time.perf_counter()
        reconciled = await reconcile(user_id, batch.facts, embeddings, stated_at=now)
        timings["reconcile_ms"] = _elapsed_ms(stage)

        # Free-plan cap: a batch that crosses the cap lands exactly at it, not over.
        reconciled = await _admit_under_free_cap(user_id, reconciled)

        stage = time.perf_counter()
        applied = await _apply_reconciled(
            user_id,
            reconciled,
            source_type=source_type,
            conversation_id=conversation_id,
            mentioned_at=now,
        )
    result = RetainResult(
        facts_extracted=result.facts_extracted,
        new=applied.new,
        updated=applied.updated,
        extended=applied.extended,
        duplicates=applied.duplicates,
        entities_linked=applied.entities_linked,
        edges_added=applied.edges_added,
    )
    timings["apply_ms"] = _elapsed_ms(stage)

    stage = time.perf_counter()
    result.episode_entries, entries_deduped = await _append_episode_entries(
        user_id, batch.episode_entries, source_type=source_type, local_now=local_now
    )
    await _summarize_rolled_over_days(user_id, today=local_now.date())
    timings["episodes_ms"] = _elapsed_ms(stage)

    stage = time.perf_counter()
    await _refresh_agenda(user_id, resolved_agenda, applied)
    timings["agenda_ms"] = _elapsed_ms(stage)

    await invalidate_user_memory_caches(user_id)
    await _schedule_post_ingest(user_id, inserted_facts=[fact for _, fact in applied.inserted])

    timings["total_ms"] = _elapsed_ms(started)
    log.set(
        memory=MemoryContext(
            operation="retain",
            source_type=source_type.value,
            facts_extracted=result.facts_extracted,
            result_count=result.new + result.updated + result.extended,
            new_count=result.new,
            updated_count=result.updated,
            extended_count=result.extended,
            duplicate_count=result.duplicates,
            entities_linked=result.entities_linked,
            edges_added=result.edges_added,
            episode_entries=result.episode_entries,
            episode_entries_deduped=entries_deduped,
            success=True,
            timings={key: float(value) for key, value in timings.items()},
        ),
    )
    return result


async def retain_single(
    user_id: str,
    content: str,
    *,
    category_path: str | None = None,
    source_type: MemorySourceType,
) -> RetainedMemory:
    """Store one explicit fact (add_memory tool / POST endpoint), skipping transcript extraction.

    Raises MemoryLimitReachedError when a free user at the cap adds a fact
    that would GROW the set — explicit adds fail LOUD (unlike passive
    ingestion, which drops silently) so the caller can upsell.
    """
    now = datetime.now(UTC)
    fact = await _build_single_fact(user_id, content, category_path, now)

    embeddings = await embed_batch([fact.content])
    async with memory_lock(MEMORY_WRITE_LOCK_KEY.format(user_id=user_id)).hold():
        reconciled = await reconcile(user_id, [fact], embeddings, stated_at=now)
        if not reconciled:
            # reconcile() drops facts the batched LLM returned no verdict for.
            raise ValueError("Memory could not be reconciled against existing memories")

        is_growth = reconciled[0].outcome is ReconcileOutcome.NEW
        if is_growth:
            remaining = await _free_cap_remaining(user_id, growth=1)
            if remaining is not None and remaining <= 0:
                raise MemoryLimitReachedError(FREE_MEMORY_FACT_LIMIT)

        applied = await _apply_reconciled(
            user_id, reconciled, source_type=source_type, conversation_id=None
        )
    await invalidate_user_memory_caches(user_id)
    await _schedule_post_ingest(
        user_id, inserted_facts=[inserted_fact for _, inserted_fact in applied.inserted]
    )

    if applied.inserted:
        row = applied.inserted[0][0]
    else:
        # DUPLICATE: surface the existing memory it collapsed into.
        target_id = reconciled[0].target_memory_id
        existing = await pg_store.get_memory(target_id, user_id) if target_id else None
        if existing is None:
            raise ValueError("Memory was deduplicated but its target no longer exists")
        row = existing

    entities = await pg_store.get_entities_for_memories([row.id])
    return RetainedMemory(
        entry=row_to_entry(row, entities.get(row.id, [])),
        outcome=reconciled[0].outcome,
    )


async def summarize_episode(user_id: str, date: date_type) -> None:
    """Summarize one journal day and embed the summary (day rollover).

    Lives here (not consolidation.py) because rollover is part of the
    ingestion flow: it fires lazily on the first retain of a new day,
    while consolidation is a separate debounced pass over the core docs.
    """
    episode = await pg_store.get_episode(user_id, date)
    if episode is None or episode.summary or not episode.entries:
        return

    # Typed local: the comprehension reads the declared entry shape, not raw keys.
    entries: list[EpisodeEntry] = journal_entries(episode)
    lines = [f"{entry['time']} {entry_text(entry)}" for entry in entries]
    summary = await summarize_episode_entries(lines, user_id=user_id)
    if summary is None:
        return

    await pg_store.set_episode_summary(user_id, date, summary)
    embedding = await embed_query(summary)
    await memory_vectors.upsert_episode(user_id, date, active_model().name, embedding)


async def _build_single_fact(
    user_id: str,
    content: str,
    category_path: str | None,
    now: datetime,
) -> ExtractedFact:
    """Build the ExtractedFact for a manual add, categorizing if needed.

    An explicit add is always durable: the user (or the agent on their behalf)
    asked for this to be remembered, so it must never expire on its own.
    """
    if category_path is not None:
        return ExtractedFact(
            content=content,
            kind=MemoryKind.FACT,
            shelf_life=MemoryShelfLife.DURABLE,
            category_path=_clamp_category_path(category_path),
            importance=DEFAULT_MEMORY_IMPORTANCE,
        )

    folder_tree = await pg_store.get_folder_tree(user_id)
    categorization = await categorize_fact(
        content,
        user_id=user_id,
        folder_tree=_format_folder_tree(folder_tree),
        current_date=now,
    )
    if categorization is None:
        return ExtractedFact(
            content=content,
            kind=MemoryKind.FACT,
            shelf_life=MemoryShelfLife.DURABLE,
            category_path=_FALLBACK_CATEGORY_PATH,
            importance=DEFAULT_MEMORY_IMPORTANCE,
        )
    return ExtractedFact(
        content=content,
        kind=categorization.kind,
        shelf_life=MemoryShelfLife.DURABLE,
        category_path=categorization.category_path,
        importance=categorization.importance,
        entities=categorization.entities,
        edges=categorization.edges,
    )


async def _apply_reconciled(
    user_id: str,
    reconciled: list[ReconciledFact],
    *,
    source_type: MemorySourceType,
    conversation_id: str | None,
    mentioned_at: datetime | None = None,
) -> _ApplyResult:
    """Write reconciled facts to Postgres and wire up the graph.

    EXTENDS supersedes its parent exactly like UPDATES: a more complete
    restatement of the same subject-attribute is a revision, not a distinct
    fact, so only the complete form stays live.
    """
    inserted: list[tuple[MemoryRecord, ExtractedFact]] = []
    new = updated = extended = duplicates = 0

    fresh: list[tuple[MemoryRecord, ExtractedFact]] = []
    for item in reconciled:
        if item.outcome is ReconcileOutcome.DUPLICATE:
            duplicates += 1
            if item.target_memory_id is not None:
                await pg_store.reaffirm_memory(
                    item.target_memory_id,
                    user_id,
                    mentioned_at=mentioned_at or datetime.now(UTC),
                    shelf_life=item.fact.shelf_life,
                    forget_after=_forget_after(
                        item.fact.shelf_life, mentioned_at, item.fact.occurred_start
                    ),
                )
            continue
        record = _build_record(
            item.fact,
            user_id=user_id,
            source_type=source_type,
            conversation_id=conversation_id,
            mentioned_at=mentioned_at,
        )
        relation = _SUPERSESSION_RELATION.get(item.outcome)
        if relation is not None and item.target_memory_id:
            row = await pg_store.supersede_memory(item.target_memory_id, user_id, record, relation)
            if row is not None:
                if relation is MemoryRelationType.EXTENDS:
                    extended += 1
                else:
                    updated += 1
                inserted.append((record, item.fact))
                continue
            # Target vanished between reconcile and apply — store it as a plain
            # new row rather than losing the fact.
        fresh.append((record, item.fact))

    if fresh:
        await pg_store.insert_memories([record for record, _ in fresh])
        new = len(fresh)
        inserted.extend(fresh)

    embeddings_by_content = {item.fact.content: item.embedding for item in reconciled}
    await memory_vectors.upsert_memories(
        user_id,
        active_model().name,
        [(record.id, embeddings_by_content[fact.content]) for record, fact in inserted],
    )
    await vector_index.index_memories(
        user_id, [(record.id, record.content) for record, _ in inserted]
    )

    entities_linked, edges_added = await _apply_graph(user_id, inserted)

    # Keep the free-cap counter in sync: only NEW grows the live set. UPDATES
    # and EXTENDS supersede (net zero) and DUPLICATEs add nothing. A no-op when
    # the counter is unseeded (paid users) or Redis is down.
    await cap_counter.adjust_live_count(user_id, new)

    return _ApplyResult(
        inserted=inserted,
        duplicates=duplicates,
        new=new,
        updated=updated,
        extended=extended,
        entities_linked=entities_linked,
        edges_added=edges_added,
    )


async def _apply_graph(
    user_id: str, inserted: list[tuple[MemoryRecord, ExtractedFact]]
) -> tuple[int, int]:
    """Upsert entities, link them to their memories, and insert edges."""
    names_types = [
        (entity.name, entity.entity_type.value) for _, fact in inserted for entity in fact.entities
    ]
    if not names_types:
        return 0, 0

    id_map = await pg_store.upsert_entities(user_id, names_types)
    entities_linked = edges_added = 0
    for record, fact in inserted:
        entity_ids = [
            id_map[entity.name.strip().lower()]
            for entity in fact.entities
            if entity.name.strip().lower() in id_map
        ]
        await pg_store.link_entities(record.id, entity_ids)
        entities_linked += len(entity_ids)

        edges = [
            (
                id_map[edge.source.strip().lower()],
                edge.relationship,
                id_map[edge.target.strip().lower()],
            )
            for edge in fact.edges
            if edge.source.strip().lower() in id_map and edge.target.strip().lower() in id_map
        ]
        edges_added += await pg_store.insert_edges(user_id, edges, record.id)
    return entities_linked, edges_added


def _transcript_chunks(messages: list[TranscriptTurn]) -> Iterator[str]:
    """Yield each exchange (a user turn and what answered it), and the user's own words apart.

    A long reply drowns an aside in the message it answers ("by the way, I moved to Goa"),
    so the exchange alone is not found by it.
    """
    exchange: list[str] = []
    for message in messages:
        content = message.get("content", "")
        if not content.strip():
            continue
        role = message.get("role", USER_ROLE)
        if role == USER_ROLE and exchange:
            yield from _exchange_windows(exchange)
            exchange = []
        exchange.append(f"{role}: {content}")
    if exchange:
        yield from _exchange_windows(exchange)


def _exchange_windows(lines: list[str]) -> Iterator[str]:
    """Yield an exchange whole, or as overlapping windows that each open with its first line."""
    text = "\n".join(lines)
    said = lines[0]
    if (
        len(lines) > 1
        and said.startswith(f"{USER_ROLE}: ")
        and TRANSCRIPT_USER_CHUNK_MIN_CHARS <= len(said) <= TRANSCRIPT_CHUNK_MAX_CHARS
    ):
        yield said
    yield text[:TRANSCRIPT_CHUNK_MAX_CHARS]
    opening = lines[0][:TRANSCRIPT_CHUNK_QUESTION_CHARS]
    step = TRANSCRIPT_CHUNK_MAX_CHARS - TRANSCRIPT_CHUNK_OVERLAP_CHARS
    for start in range(step, len(text) - TRANSCRIPT_CHUNK_OVERLAP_CHARS, step):
        yield f"{opening}\n...\n{text[start : start + TRANSCRIPT_CHUNK_MAX_CHARS]}"


async def _store_conversation_chunks(
    user_id: str,
    messages: list[TranscriptTurn],
    *,
    conversation_id: str,
    local_now: datetime,
) -> None:
    """Embed the raw transcript, one chunk per exchange (verbatim retention tier).

    Extracted facts compress a conversation, which loses verbatim
    micro-details ("the exact move GAIA suggested", "the 27th item in that
    list"). A chunk is keyed by its own text, so storing the same exchange
    again rewrites it and a later exchange never replaces an earlier one.
    """
    chunks = list(dict.fromkeys(_transcript_chunks(messages)))
    if len(chunks) > TRANSCRIPT_CHUNKS_PER_INGEST_CAP:
        log.warning(
            "memory_transcript_chunks_capped",
            conversation_id=conversation_id,
            dropped=len(chunks) - TRANSCRIPT_CHUNKS_PER_INGEST_CAP,
        )
        chunks = chunks[-TRANSCRIPT_CHUNKS_PER_INGEST_CAP:]
    if not chunks:
        return

    embeddings = await embed_batch(chunks)
    await memory_vectors.upsert_conversation_chunks(
        user_id,
        active_model().name,
        [
            ConversationChunk(
                id=f"{user_id}:{conversation_id}:{hashlib.sha256(chunk.encode()).hexdigest()[:16]}",
                conversation_id=conversation_id,
                date=local_now.date(),
                content=chunk,
                embedding=embedding,
            )
            for chunk, embedding in zip(chunks, embeddings, strict=True)
        ],
    )


def _normalize_entry(text: str) -> str:
    """Whitespace/case-normalized entry text, the unit the dedupe compares."""
    return " ".join(text.lower().split())


def _is_near_duplicate(candidate: str, seen: list[str]) -> bool:
    """Whether a normalized entry restates any already-seen one.

    The quick ratios are difflib's upper bounds on ratio(), so a pair they
    already rule out skips the quadratic match without changing the answer.
    """
    for prior in seen:
        if candidate == prior:
            return True
        matcher = SequenceMatcher(None, candidate, prior)
        if (
            matcher.real_quick_ratio() >= EPISODE_ENTRY_DEDUPE_RATIO
            and matcher.quick_ratio() >= EPISODE_ENTRY_DEDUPE_RATIO
            and matcher.ratio() >= EPISODE_ENTRY_DEDUPE_RATIO
        ):
            return True
    return False


def _novel_entries(entries: list[str], seen: list[str]) -> list[str]:
    """Return the entries that restate neither a seen entry nor an earlier kept one."""
    seen = list(seen)
    kept: list[str] = []
    for text in entries:
        normalized = _normalize_entry(text)
        if _is_near_duplicate(normalized, seen):
            continue
        kept.append(text)
        seen.append(normalized)
    return kept


async def _append_episode_entries(
    user_id: str,
    entries: list[str],
    *,
    source_type: MemorySourceType,
    local_now: datetime,
) -> tuple[int, int]:
    """Append today's novel journal lines; returns (appended, deduped).

    local_now decides both the journal day and the entry's stamped clock
    time. Today's entries are re-read HERE rather than reused from retain's
    earlier snapshot, since back-to-back retains race.
    """
    if not entries:
        return 0, 0
    episode = await pg_store.get_episode(user_id, local_now.date())
    seen = [_normalize_entry(entry_text(entry)) for entry in journal_entries(episode)]
    # A thread: the comparison is quadratic in a busy day's entries (2.8s of
    # event-loop time in 17min, prod), and a turn's reply shares that loop.
    kept = await asyncio.to_thread(_novel_entries, entries, seen)
    if not kept:
        return 0, len(entries)
    timestamp = local_now.strftime(EPISODE_ENTRY_TIME_FORMAT)
    episode_entries: list[pg_store.EpisodeEntry] = [
        {"time": timestamp, "text": text, "source": source_type.value} for text in kept
    ]
    await pg_store.append_episode_entries(user_id, local_now.date(), episode_entries)
    return len(episode_entries), len(entries) - len(kept)


async def _summarize_rolled_over_days(user_id: str, today: date_type) -> None:
    """Lazily summarize any past day that has entries but no summary yet."""
    for date in await pg_store.get_unsummarized_episode_dates(user_id, today):
        await summarize_episode(user_id, date)


async def _schedule_post_ingest(
    user_id: str,
    *,
    inserted_facts: list[ExtractedFact],
) -> None:
    """Fire-and-forget follow-ups after every ingestion.

    The projection sync always runs (journal entries change even when no
    fact landed; the hash gate makes true no-ops ~free). Consolidation is
    debounced and only scheduled for the docs this ingestion touched.
    """
    schedule_memory_vfs_sync(user_id)
    doc_types = infer_doc_types(inserted_facts)
    if doc_types:
        await schedule_consolidation(user_id, doc_types)


def _elapsed_ms(since: float) -> int:
    """Milliseconds elapsed since a perf_counter() reading."""
    return int((time.perf_counter() - since) * 1000)


def _format_folder_tree(folders: list[tuple[str, int]]) -> str:
    """Render (category_path, count) rows for the extraction prompt."""
    return "\n".join(f"- {path} ({count})" for path, count in folders)


def _clamp_category_path(path: str | None) -> str:
    """Normalize an LLM-chosen folder path to the maximum tree depth."""
    if not path:
        return _FALLBACK_CATEGORY_PATH
    segments = [
        stripped
        for segment in path.split("/")
        if (stripped := segment.strip())
        and stripped not in {".", ".."}
        and "\\" not in stripped
        and "\x00" not in stripped
    ]
    return "/".join(segments[:CATEGORY_PATH_MAX_DEPTH]) or _FALLBACK_CATEGORY_PATH


def _build_record(
    fact: ExtractedFact,
    *,
    user_id: str,
    source_type: MemorySourceType,
    conversation_id: str | None,
    mentioned_at: datetime | None = None,
) -> MemoryRecord:
    """Map an extracted fact onto an unsaved ORM row (no lineage fields).

    mentioned_at is set explicitly only when the caller replays a
    historical session; otherwise the column default (now) applies.
    """
    values: dict[str, object] = {
        "user_id": user_id,
        "kind": fact.kind.value,
        "shelf_life": fact.shelf_life.value,
        "content": fact.content,
        "category_path": _clamp_category_path(fact.category_path),
        "occurred_start": fact.occurred_start,
        "occurred_end": fact.occurred_end,
        "forget_after": _forget_after(fact.shelf_life, mentioned_at, fact.occurred_start),
        "importance": fact.importance,
        "source_type": source_type.value,
        "source_conversation_id": conversation_id,
    }
    if mentioned_at is not None:
        values["mentioned_at"] = mentioned_at
    return MemoryRecord(**values)
