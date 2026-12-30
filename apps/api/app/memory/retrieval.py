"""Hybrid recall — the zero-LLM read path (plan F3, target <150ms P95).

recall fuses dense ANN (pgvector) and weighted FTS (Postgres) with RRF,
cross-encoder reranks the fused candidates, blends recency and importance
boosts, and optionally expands one hop through the entity graph.

Episode journal lines are deliberately NOT fused into recall: they are
activity logs, not atomic facts, and surfacing them as pseudo-memories would
pollute the contract (no lineage, no category, no importance). Tools that
want "when did I last talk about X" use recall_episodes instead, which
combines verbatim entry matching over the last 14 days with semantic search
over day summaries.
"""

import asyncio
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, date as date_type, datetime, timedelta
import hashlib
import math
import time
import unicodedata
import uuid

from app.constants.memory import (
    ANN_CANDIDATES,
    CHAT_EXCHANGES,
    CHAT_MESSAGES,
    CHAT_SAID_MAX_CHARS,
    CHATS_READ_WHOLE,
    CONFIDENT_RERANK_LOGIT,
    DEFAULT_EPISODE_RECALL_LIMIT,
    DEFAULT_RECALL_LIMIT,
    EPISODE_ENTRY_CANDIDATES,
    EPISODE_SEARCH_DAYS,
    EPISODE_SEARCH_MIN_TOKEN_LENGTH,
    FTS_CANDIDATES,
    GRAPH_EXPANSION_MAX_SIBLINGS,
    GRAPH_EXPANSION_SOURCE_RESULTS,
    IMPORTANCE_BOOST_BASE,
    IMPORTANCE_BOOST_WEIGHT,
    MAX_WEAK_RESULTS,
    MEMORY_SEARCH_CACHE_PATTERN,
    MEMORY_SEARCH_CACHE_TTL,
    RECENCY_BOOST_DECAY_DAYS,
    RECENCY_BOOST_WEIGHT,
    RELEVANCE_DROPOFF_RATIO,
    RERANK_BLEND_WEIGHT,
    RERANK_CANDIDATES,
    SAID_BEFORE,
    SAID_BEFORE_MIN_SIMILARITY,
    SAID_MAX_CHARS,
    MemoryRelationType,
)
from app.db.memory_scope import EVERYTHING, RecallScope, TimeWindow
from app.db.redis import delete_cache
from app.db.tables.memory import MemoryEntity, MemoryRecord
from app.db.vector import memory_chats, memory_vectors
from app.db.vector.memory_chats import ChatPassage, PassageSearch
from app.decorators.caching import Cacheable
from app.embeddings.engine import FAIL_FAST_ERRORS, active_model, embed_query, rerank
from app.memory import pg_store
from app.memory.fusion import fuse
from app.memory.mappers import row_to_entry
from app.memory.pg_store.episodes import entry_text
from app.memory.user_time import local_today
from app.models.memory_models import MemoryEntry, MemorySearchResult
from app.utils.log_identifiers import user_text_shape
from shared.py.wide_events import MemoryContext, UserContext, log

_SECONDS_PER_DAY = 86_400.0


@dataclass
class EpisodeHit:
    """One journal match: a verbatim entry line or a semantic day summary."""

    date: date_type
    text: str
    time: str | None = None
    score: float | None = None


def _recall_cache_key(
    _func_name: str,
    user_id: str,
    query: str,
    *,
    limit: int = DEFAULT_RECALL_LIMIT,
    scope: RecallScope = EVERYTHING,
    include_graph_expansion: bool = True,
) -> str:
    """Build the cache key for recall: user:{id}:memories:{digest}.

    The prefix must match MEMORY_SEARCH_CACHE_PATTERN, invalidated on every
    ingestion. All non-user parameters are digested so calls differing in
    any knob never collide.
    """
    payload = f"{query}|{limit}|{scope!r}|{include_graph_expansion}"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    return f"user:{user_id}:memories:{digest}"


async def invalidate_recall_cache(user_id: str) -> None:
    """Drop every cached recall result for a user (called on ingestion)."""
    await delete_cache(MEMORY_SEARCH_CACHE_PATTERN.format(user_id=user_id))


@Cacheable(
    key_generator=_recall_cache_key,
    ttl=MEMORY_SEARCH_CACHE_TTL,
)
async def recall(
    user_id: str,
    query: str,
    *,
    limit: int = DEFAULT_RECALL_LIMIT,
    scope: RecallScope = EVERYTHING,
    include_graph_expansion: bool = True,
) -> MemorySearchResult:
    """Hybrid memory search: ANN + FTS -> RRF -> rerank -> boosts -> graph hop."""
    timings: dict[str, int] = {}
    started = time.perf_counter()

    ann_result, fts_hits = await asyncio.gather(
        _ann_search(user_id, query, scope, timings),
        _fts_search(user_id, query, scope, timings),
    )
    ann_hits = ann_result or []

    rows = {str(row.id): row for row, _ in [*ann_hits, *fts_hits]}
    candidates = [
        rows[memory_id]
        for memory_id in fuse(
            (1.0, [str(row.id) for row, _ in ann_hits]), (1.0, [str(row.id) for row, _ in fts_hits])
        )
    ]

    stage = time.perf_counter()
    siblings = (
        await pg_store.get_sibling_memories(
            user_id,
            # The strongest matches name the people and things worth following.
            [row.id for row in candidates[:GRAPH_EXPANSION_SOURCE_RESULTS]],
            exclude_ids=[row.id for row in candidates],
            limit=GRAPH_EXPANSION_MAX_SIBLINGS,
            scope=scope.across_folders(),
        )
        if include_graph_expansion and candidates
        else []
    )
    # The rerank budget caps the BASE pool only (capping the combined pool would
    # drop siblings once base fills the budget) and never below the caller's
    # limit, so a 20-result search is not truncated; chat asks for 8 and keeps it.
    candidates = candidates[: max(RERANK_CANDIDATES, limit)] + siblings
    timings["siblings_ms"] = _elapsed_ms(stage)

    stage = time.perf_counter()
    # Rerank the combined base+sibling pool together so siblings compete on real
    # query relevance, not a fixed score; the dropoff then cuts the weak tail.
    # What an entry shows besides its row is read meanwhile, for the whole pool.
    ann_similarity = {str(row.id): similarity for row, similarity in ann_hits}
    fts_ids = {str(row.id) for row, _ in fts_hits}
    scored, details = await asyncio.gather(
        _rerank_and_boost(query, candidates, ann_similarity=ann_similarity, fts_ids=fts_ids),
        _entry_details(candidates),
    )
    timings["rerank_ms"] = _elapsed_ms(stage)

    kept = _cap_weak_results(_drop_below_relevance(scored))[:limit]
    entries = [details.entry(row, score) for row, score in kept]

    timings["total_ms"] = _elapsed_ms(started)
    log.set(
        user=UserContext(id=user_id),
        memory=MemoryContext(
            operation="recall",
            query=user_text_shape(query),
            result_count=len(entries),
            ann_hits=len(ann_hits),
            fts_hits=len(fts_hits),
            candidate_count=len(candidates),
            success=True,
            timings={key: float(value) for key, value in timings.items()},
        ),
    )
    degraded_reasons = []
    if ann_result is None:
        degraded_reasons.append("embed_query_skipped")
    if scored and not scored[0].reranked:
        degraded_reasons.append("rerank_skipped")
    if degraded_reasons:
        log.warning("memory_recall_degraded", reasons=degraded_reasons, result_count=len(entries))
    return MemorySearchResult(
        memories=entries,
        total_count=len(entries),
        has_confident_match=any(item.confident for item in scored),
        degraded=bool(degraded_reasons),
    )


async def recall_episodes(
    user_id: str,
    query: str,
    limit: int = DEFAULT_EPISODE_RECALL_LIMIT,
    *,
    window: TimeWindow = TimeWindow(),
) -> list[EpisodeHit]:
    """Search the journal: verbatim recent entries first, then day summaries.

    Entry hits (token ILIKE over the window, by default the last
    EPISODE_SEARCH_DAYS days) are exact evidence of activity, so they outrank semantic summary hits,
    which extend coverage to any past day whose rollover summary matches.
    """
    tokens = tokenize(query)
    # Journal days are keyed by the user's LOCAL date (user_time.py); a UTC
    # anchor started the window a day early/late at timezone edges and could
    # exclude the newest local day entirely.
    entries_window = window
    if window.since is None:
        last_day = window.until or await local_today(user_id)
        entries_window = replace(window, since=last_day - timedelta(days=EPISODE_SEARCH_DAYS))
    entry_rows, summary_hits = await asyncio.gather(
        pg_store.search_episode_entries(
            user_id, tokens, window=entries_window, limit=EPISODE_ENTRY_CANDIDATES
        ),
        _episode_summary_search(user_id, query, limit, window),
    )

    hits = [_episode_hit(date, entry) for date, entry in entry_rows]
    seen_dates = {hit.date for hit in hits}
    hits.extend(hit for hit in summary_hits if hit.date not in seen_dates)
    return hits[:limit]


def _episode_hit(date: date_type, entry: pg_store.EpisodeEntry) -> EpisodeHit:
    """Return one journal match carrying its date."""
    return EpisodeHit(date=date, text=entry_text(entry), time=entry["time"])


async def _embed_query_interactive(query: str) -> list[float] | None:
    """Embed a recall query, or None when the model failed fast.

    Recall runs on the user's turn, so a slow or failing embedder
    degrades to the FTS leg alone (None here) instead of holding or failing the
    turn: a degraded order beats no memories. Mirrors _rerank_scores.
    """
    try:
        return await embed_query(query, interactive=True)
    except FAIL_FAST_ERRORS as exc:
        log.warning(
            "memory_embed_query_skipped",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return None


async def _ann_search(
    user_id: str, query: str, scope: RecallScope, timings: dict[str, int]
) -> list[tuple[MemoryRecord, float]] | None:
    """Embed the query and run dense ANN over the user's latest memories.

    Returns None when the embedder failed fast, so recall degrades
    to FTS-only rather than failing the turn, and knows it did.
    """
    stage = time.perf_counter()
    embedding = await _embed_query_interactive(query)
    timings["embed_ms"] = _elapsed_ms(stage)
    if embedding is None:
        return None

    stage = time.perf_counter()
    hits = await memory_vectors.nearest_memories(
        user_id, active_model().name, embedding, ANN_CANDIDATES, scope=scope
    )
    timings["ann_ms"] = _elapsed_ms(stage)
    return hits


async def _fts_search(
    user_id: str, query: str, scope: RecallScope, timings: dict[str, int]
) -> list[tuple[MemoryRecord, float]]:
    """Weighted Postgres FTS over live memories."""
    stage = time.perf_counter()
    hits = await pg_store.fts_search(user_id, query, FTS_CANDIDATES, scope=scope)
    timings["fts_ms"] = _elapsed_ms(stage)
    return hits


@dataclass
class _ScoredCandidate:
    """A candidate with its blended relevance, boosted score, and confidence verdict.

    base is the blended pre-boost relevance and decides ordering together
    with the boosts folded into score; relevance is the cross-encoder's
    calibrated (sigmoid) verdict alone and decides survival against the
    relevance dropoff — the blend's cosine leg is proportional to the pool's
    best cosine, which floors every candidate high and cannot tell an
    incidental graph sibling from a real answer the way the absolute
    cross-encoder signal can.
    """

    row: MemoryRecord
    base: float
    relevance: float
    score: float
    confident: bool
    reranked: bool = True


async def _rerank_and_boost(
    query: str,
    candidates: list[MemoryRecord],
    *,
    ann_similarity: dict[str, float],
    fts_ids: set[str],
) -> list[_ScoredCandidate]:
    """Blend cross-encoder relevance with retrieval rank (base), then apply recency/importance boosts.

    Both normalizations are absolute-preserving (sigmoid logit; cosine over
    the pool's best), not min-max, so a hair-thin gap doesn't get stretched
    past the relevance dropoff. Each candidate also gets a confidence verdict
    (strong cosine/logit or a keyword anchor) used to cap weak results downstream.
    """
    if not candidates:
        return []
    raw_scores = await _rerank_scores(query, [row.content for row in candidates])
    total = len(candidates)
    rank_fallback = [1.0 - (index / total) for index in range(total)]
    cosines = [ann_similarity.get(str(row.id)) for row in candidates]
    known = [value for value in cosines if value is not None]
    top_cosine = max(known) if known else 0.0  # pragma: no mutate — dead else: never read
    retrieval_norm = [
        ((cosine / top_cosine) if top_cosine > 0 else 0.0)
        if cosine is not None
        else rank_fallback[index]
        for index, cosine in enumerate(cosines)
    ]
    now = datetime.now(UTC)

    scored: list[_ScoredCandidate] = []
    for index, row in enumerate(candidates):
        retrieval_score = retrieval_norm[index]
        if raw_scores is not None:
            raw = raw_scores[index]
            relevance = _sigmoid(raw)
            base = RERANK_BLEND_WEIGHT * relevance + (1.0 - RERANK_BLEND_WEIGHT) * retrieval_score
            rerank_confident = raw >= CONFIDENT_RERANK_LOGIT
        else:
            # Sidecar failed fast on this turn: rank by dense+FTS retrieval alone
            # rather than block the turn. A degraded order beats no memories.
            relevance = retrieval_score
            base = retrieval_score
            rerank_confident = False
        scored.append(
            _ScoredCandidate(
                row=row,
                base=base,
                relevance=relevance,
                score=base * _recency_boost(row, now) * _importance_boost(row),
                confident=(
                    ann_similarity.get(str(row.id), 0.0) >= active_model().confident_cosine
                    or rerank_confident
                    or str(row.id) in fts_ids
                ),
                reranked=raw_scores is not None,
            )
        )
    scored.sort(key=lambda item: item.score, reverse=True)
    return scored


async def _rerank_scores(query: str, documents: list[str]) -> list[float] | None:
    """Cross-encoder scores for recall, or None when the model failed fast.

    Recall runs on the user's turn, so a slow reranker degrades to
    retrieval-order ranking (None here) instead of holding the turn.
    """
    try:
        return await rerank(query, documents, interactive=True)
    except FAIL_FAST_ERRORS as exc:
        log.warning(
            "memory_rerank_skipped",
            error=str(exc),
            error_type=type(exc).__name__,
            document_count=len(documents),
        )
        return None


def _cap_weak_results(scored: list[_ScoredCandidate]) -> list[tuple[MemoryRecord, float]]:
    """Keep all confident results but at most MAX_WEAK_RESULTS unproven ones.

    An unanswerable query produces only weak candidates, so it returns a couple
    of semi-related items at most instead of a full page of noise; a real
    query keeps its confident cluster untouched.
    """
    kept: list[tuple[MemoryRecord, float]] = []
    weak_kept = 0
    for item in scored:
        if not item.confident:
            if weak_kept >= MAX_WEAK_RESULTS:
                continue
            weak_kept += 1
        kept.append((item.row, item.score))
    return kept


def _sigmoid(logit: float) -> float:
    """Calibrated 0-1 relevance from a cross-encoder logit (numerically stable)."""
    if logit >= 0:  # pragma: no mutate — at 0 both branches yield exactly 0.5
        return 1.0 / (1.0 + math.exp(-logit))
    exp_logit = math.exp(logit)
    return exp_logit / (1.0 + exp_logit)


def _recency_boost(row: MemoryRecord, now: datetime) -> float:
    """Exponentially decayed bonus for recently mentioned memories."""
    mentioned = row.mentioned_at or row.created_at
    age_days = max((now - mentioned).total_seconds() / _SECONDS_PER_DAY, 0.0)
    return 1.0 + RECENCY_BOOST_WEIGHT * math.exp(-age_days / RECENCY_BOOST_DECAY_DAYS)


def _importance_boost(row: MemoryRecord) -> float:
    """Linear bonus for memories the extractor judged important."""
    return IMPORTANCE_BOOST_BASE + IMPORTANCE_BOOST_WEIGHT * row.importance


@dataclass(frozen=True)
class _EntryDetails:
    """What the entries of a pool show besides their own rows: linked entities, and what each replaced."""

    entities: dict[uuid.UUID, list[MemoryEntity]]
    replaced: dict[uuid.UUID, str]

    def entry(self, row: MemoryRecord, score: float) -> MemoryEntry:
        """Map one of the pool's rows to its API entry."""
        entry = row_to_entry(row, self.entities.get(row.id, []), relevance_score=round(score, 4))
        entry.previous_content = self.replaced.get(row.id)
        return entry


async def _entry_details(rows: list[MemoryRecord]) -> _EntryDetails:
    """Read the pool's entities and replaced versions in one round.

    A replaced version that was forgotten or expired is left out: deleted content must
    never ride back into the prompt via its successor.
    """
    if not rows:
        return _EntryDetails(entities={}, replaced={})
    updates = [
        row
        for row in rows
        if row.parent_id is not None and row.relation_type == MemoryRelationType.UPDATES.value
    ]
    entities, parents = await asyncio.gather(
        pg_store.get_entities_for_memories([row.id for row in rows]),
        pg_store.get_memories_by_ids(rows[0].user_id, [str(row.parent_id) for row in updates]),
    )
    now = datetime.now(UTC)
    readable = {
        parent.id: parent.content
        for parent in parents
        if not parent.is_forgotten and (parent.forget_after is None or parent.forget_after > now)
    }
    return _EntryDetails(
        entities=entities,
        replaced={
            row.id: readable[row.parent_id]
            for row in updates
            if row.parent_id is not None and row.parent_id in readable
        },
    )


async def build_entries(scored: list[tuple[MemoryRecord, float]]) -> list[MemoryEntry]:
    """Map ranked (record, score) pairs to API entries with their entities and what they replaced."""
    details = await _entry_details([row for row, _ in scored])
    return [details.entry(row, score) for row, score in scored]


@dataclass(frozen=True)
class RecalledChat:
    """A past chat on one day, in the words that were used."""

    #: When its first words shown were said, on the user's clock.
    began: datetime
    #: What the user said: all of it when whole, else only what comes close to the query.
    said: list[str]
    whole: bool
    #: The exchanges that come close to the query.
    exchanges: list[str]


async def said_before(
    user_id: str,
    request: str,
    *,
    conversation_id: str | None,
    limit: int = SAID_BEFORE,
    min_similarity: float = SAID_BEFORE_MIN_SIMILARITY,
) -> list[ChatPassage]:
    """Return what the user said in past chats that bears on a request, closest first."""
    model_name = active_model().name
    if not await memory_chats.has_passages(
        user_id, model_name, exclude_conversation_id=conversation_id
    ):
        return []
    embedding = await _embed_query_interactive(request)
    if embedding is None:
        return []
    return await memory_chats.nearest_said(
        user_id,
        model_name,
        embedding,
        PassageSearch(limit, min_similarity=min_similarity, in_view=conversation_id),
    )


async def recall_chats(
    user_id: str, query: str, *, window: TimeWindow = TimeWindow()
) -> list[RecalledChat]:
    """Return the past chats a query is about, oldest first.

    What the user said is short and holds most answers, so the closest chats are read back with
    all of it, and any other chat with the messages that come close. The replies are long and
    mostly beside the point: only the closest are shown.
    """
    # Not degraded to an empty result: that would tell the user they never said it.
    embedding = await embed_query(query, interactive=True)
    model, words = active_model().name, sorted(set(tokenize(query)))
    best, messages, exchanges = await asyncio.gather(
        memory_chats.nearest_chats(
            user_id, model, embedding, words, CHATS_READ_WHOLE, window=window
        ),
        memory_chats.nearest_said(user_id, model, embedding, PassageSearch(CHAT_MESSAGES, window)),
        memory_chats.nearest_exchanges(
            user_id, model, embedding, PassageSearch(CHAT_EXCHANGES, window)
        ),
    )
    whole = await memory_chats.said_in(user_id, best)
    close, replies = _by_chat(messages), _by_chat(exchanges)
    recalled = [
        _recalled(whole.get(chat, []), close[chat], replies[chat])
        for chat in whole.keys() | close.keys() | replies.keys()
    ]
    return sorted(recalled, key=lambda chat: chat.began)


def _recalled(
    whole: list[ChatPassage], close: list[ChatPassage], replies: list[ChatPassage]
) -> RecalledChat:
    """Put a chat together: all the user said when it is read whole, else what came close."""
    # A message found by one of its sentences knows which; the same message read whole does not.
    said = sorted({p.seq: p for p in [*whole, *close]}.values(), key=lambda p: p.seq)
    excerpts = [passage.excerpt(SAID_MAX_CHARS) for passage in said]
    return RecalledChat(
        began=min(datetime.combine(p.chat[1], p.time) for p in [*said, *replies]),
        said=_within(excerpts, CHAT_SAID_MAX_CHARS) if whole else excerpts,
        whole=bool(whole),
        exchanges=[passage.content for passage in replies],
    )


def _by_chat(passages: list[ChatPassage]) -> defaultdict[memory_chats.ChatDay, list[ChatPassage]]:
    """Return the passages of each chat, in the order they were said."""
    found: defaultdict[memory_chats.ChatDay, list[ChatPassage]] = defaultdict(list)
    for passage in sorted(passages, key=lambda passage: passage.seq):
        found[passage.chat].append(passage)
    return found


def _within(lines: list[str], max_chars: int) -> list[str]:
    """Return the lines that fit, in order."""
    kept: list[str] = []
    for line in lines:
        max_chars -= len(line)
        if max_chars < 0:
            break
        kept.append(line)
    return kept


async def _episode_summary_search(
    user_id: str, query: str, limit: int, window: TimeWindow
) -> list[EpisodeHit]:
    """Semantic search over embedded day summaries."""
    embedding = await _embed_query_interactive(query)
    if embedding is None:
        return []
    hits = await memory_vectors.nearest_episodes(
        user_id, active_model().name, embedding, limit, window=window
    )
    return [
        EpisodeHit(date=hit.date, text=hit.summary, score=round(hit.similarity, 4)) for hit in hits
    ]


def tokenize(query: str) -> list[str]:
    """Lowercase words, in any script, long enough to be meaningful."""
    spaced = "".join(
        char if _is_word_char(char) else " " for char in query.lower().replace("\u2019", "'")
    )
    return [word for word in spaced.split() if len(word) >= EPISODE_SEARCH_MIN_TOKEN_LENGTH]


def _is_word_char(char: str) -> bool:
    """Whether char is part of a word: a letter, a digit, an apostrophe, or a mark on a letter.

    Hindi and other Indic vowels are combining marks, which \\w leaves out.
    """
    category = unicodedata.category(char)
    return char == "'" or category[0] in ("L", "M") or category == "Nd"


def _drop_below_relevance(scored: list[_ScoredCandidate]) -> list[_ScoredCandidate]:
    """Trim the weak-match tail (and low-score graph siblings) below the relevance cliff.

    Survives on the CROSS-ENCODER's calibrated relevance, not the blended or
    boosted score: the blend's cosine leg floors every candidate high
    (measured: an off-topic sibling kept 72% blended base at 9% relevance).
    A CONFIDENT candidate is never dropped regardless of relevance.
    """
    if not scored:
        return scored
    top = max(item.relevance for item in scored)
    if top <= 0:
        return scored
    floor = top * RELEVANCE_DROPOFF_RATIO
    return [item for item in scored if item.confident or item.relevance >= floor]


def _elapsed_ms(since: float) -> int:
    """Milliseconds elapsed since a perf_counter() reading."""
    return int((time.perf_counter() - since) * 1000)
