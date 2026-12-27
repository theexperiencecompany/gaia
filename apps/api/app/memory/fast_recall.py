"""The comms fast lane: a turn's memories in one budgeted step in front of the reply.

The query's embedding starts when the request arrives on a hosted model, so it
runs alongside the rest of the turn's setup, and is matched against the user's
vectors in Postgres. Meanwhile one query reads the memories pinned by the
background recall of the conversation's previous exchange and any memory
sharing a word with the message; the semantic hits rank first. No rerank: it lowered retrieval quality on LongMemEval and cost
2.3s p50 in prod.
"""

import asyncio
from collections.abc import Sequence

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from pydantic import TypeAdapter

from app.constants.memory import (
    COMMS_MEMORY_RECALL_LIMIT,
    FAST_RECALL_MAX_TOKENS,
    FAST_RECALL_MIN_SIMILARITY,
    FAST_RECALL_SEMANTIC_BUDGET_SECONDS,
    FAST_RECALL_SEMANTIC_K,
    MEMORY_VECTOR_MODEL,
    PRECOMPUTED_RECALL_KEY,
    PRECOMPUTED_RECALL_LIMIT,
    PRECOMPUTED_RECALL_TTL,
)
from app.db.redis import redis_cache
from app.db.tables.memory import MemoryRecord
from app.db.vector import memory_vectors
from app.embeddings import hosted
from app.embeddings.engine import embed_query
from app.memory import cap_counter, pg_store
from app.memory.engine import memory_engine
from app.memory.retrieval import build_entries, tokenize
from app.models.memory_models import MemoryEntry
from app.services.latency_metrics import observe_fast_recall_semantic_missed
from app.utils.background_tasks import spawn_background_task
from shared.py.wide_events import log

_PINNED_IDS = TypeAdapter(list[str])

#: Background task name of the lane's semantic step; its failures emit under it.
SEMANTIC_STEP_TASK = "fast_recall_semantic"


def fts_tokens(query: str) -> list[str]:
    """Return the query's distinct words, safe to OR into a tsquery, in order and capped."""
    words = dict.fromkeys(word for token in tokenize(query) if (word := token.replace("'", "")))
    return list(words)[:FAST_RECALL_MAX_TOKENS]


async def _semantic_rows(user_id: str, query: str) -> list[tuple[MemoryRecord, float]]:
    if not hosted.configured():
        return []
    vector = await embed_query(query, interactive=True)
    return await memory_vectors.nearest_memories(
        user_id,
        MEMORY_VECTOR_MODEL,
        vector,
        FAST_RECALL_SEMANTIC_K,
        min_similarity=FAST_RECALL_MIN_SIMILARITY,
    )


async def _semantic_in_time(user_id: str, query: str) -> list[tuple[MemoryRecord, float]]:
    """Return the semantic hits that land within the lane's semantic budget, else none.

    The step is a managed background task, shielded from the wait: a late one
    keeps running, so the embedding is ready for the next turn, and a failure is
    reported whichever way the lane exits.
    """
    step = spawn_background_task(_semantic_rows(user_id, query), name=SEMANTIC_STEP_TASK)
    try:
        return await asyncio.wait_for(asyncio.shield(step), FAST_RECALL_SEMANTIC_BUDGET_SECONDS)
    except TimeoutError:
        observe_fast_recall_semantic_missed()
        log.set_ns("memory_fast_recall", semantic="late")
        return []


async def store_precomputed(user_id: str, conversation_id: str, memory_ids: list[str]) -> None:
    """Pin memory ids for the conversation's next turn."""
    if not redis_cache.client:
        return
    await redis_cache.client.set(
        PRECOMPUTED_RECALL_KEY.format(user_id=user_id, conversation_id=conversation_id),
        _PINNED_IDS.dump_json(memory_ids).decode(),
        ex=PRECOMPUTED_RECALL_TTL,
    )


async def _pinned_ids(user_id: str, conversation_id: str | None) -> list[str]:
    if conversation_id is None or not redis_cache.client:
        return []
    raw = await redis_cache.client.get(
        PRECOMPUTED_RECALL_KEY.format(user_id=user_id, conversation_id=conversation_id)
    )
    return _PINNED_IDS.validate_json(raw) if raw else []


async def _pinned_and_word_rows(
    user_id: str, query: str, conversation_id: str | None
) -> list[tuple[MemoryRecord, float]]:
    pinned = await _pinned_ids(user_id, conversation_id)
    tokens = fts_tokens(query)
    if not (pinned or tokens):
        return []
    return await pg_store.fast_candidates(user_id, tokens, pinned, COMMS_MEMORY_RECALL_LIMIT)


async def user_has_live_memories(user_id: str) -> bool:
    """Return False when Redis/Postgres confirms user_id has zero live memories (skips hosted embed).

    When Redis is unavailable (e.g. unit tests), returns True so callers fall through cleanly.
    """
    if redis_cache.redis is None:
        return True
    cached = await cap_counter.get_cached_live_count(user_id)
    if cached is not None:
        return cached > 0
    try:
        count = await pg_store.count_live_memories(user_id)
    except Exception:
        return True
    await cap_counter.set_cached_live_count(user_id, count)
    return count > 0


async def fast_recall(
    user_id: str, query: str, *, conversation_id: str | None
) -> list[MemoryEntry]:
    """Return the turn's memories: semantic matches, then pinned, then any sharing a word.

    The word search (tens of ms on a large memory set) runs during the semantic wait.
    """
    if not await user_has_live_memories(user_id):
        return []
    semantic, rest = await asyncio.gather(
        _semantic_in_time(user_id, query), _pinned_and_word_rows(user_id, query, conversation_id)
    )
    seen = {row.id for row, _ in semantic}
    rows = [*semantic, *(hit for hit in rest if hit[0].id not in seen)][:COMMS_MEMORY_RECALL_LIMIT]
    return await build_entries(rows) if rows else []


def _last_text(messages: Sequence[AnyMessage], kind: type[HumanMessage | AIMessage]) -> str:
    texts = (m.text for m in reversed(messages) if isinstance(m, kind) and m.text)
    return next(texts, "")  # pragma: no mutate — the exchange join drops empty text


async def precompute_next_turn(
    user_id: str, conversation_id: str, messages: Sequence[AnyMessage]
) -> None:
    """Run the deep recall on the exchange that just ended and pin it for the next turn."""
    if not await user_has_live_memories(user_id):
        return
    exchange = "\n".join(
        text
        for text in (_last_text(messages, HumanMessage), _last_text(messages, AIMessage))
        if text
    )
    if not exchange:
        return
    result = await memory_engine.recall(user_id, exchange, limit=PRECOMPUTED_RECALL_LIMIT)
    await store_precomputed(
        user_id, conversation_id, [memory.id for memory in result.memories if memory.id]
    )
