"""ARQ task that garbage-collects LangGraph Postgres checkpoints, nightly, in four phases.

1. Orphan sweep: deletes a thread whose conversation no longer exists in Postgres.
2. Stale spawn sweep: reclaims a spawned subagent's thread past the retention window;
   the orphan sweep can't, since the thread embeds a live conversation's uuid.
3. Version prune: messages is a DeltaChannel, reconstructed by walking back to the
   nearest snapshot, so this keeps that contiguous parent chain from each head and
   deletes only strictly older ancestors. Heads with pending writes are skipped.
4. Superseded state strip: a head and its parent stay whole; older checkpoints are
   read only for the messages replay, so their other writes and blobs go.

3 and 4 visit only the threads written in the last CHECKPOINT_ACTIVE_WINDOW_DAYS. Nothing new can
go from an idle one, and re-reading every thread each night starved live queries of the disk.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import re
from typing import TypedDict, cast
from uuid import UUID

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncCursor
from psycopg.rows import TupleRow
from psycopg_pool import AsyncConnectionPool

from app.agents.core.graph_builder.checkpointer_manager import get_checkpointer_manager
from app.constants.general import (
    CHECKPOINT_ACTIVE_WINDOW_DAYS,
    CHECKPOINT_EMPTY_BLOB_TYPE,
    CHECKPOINT_MESSAGES_CHANNEL,
    CHECKPOINT_ORPHAN_SWEEP_MAX_THREADS,
    CHECKPOINT_PRUNE_MAX_THREADS_PER_RUN,
    CHECKPOINT_PRUNE_MIN_CHECKPOINTS,
    CHECKPOINT_SPAWN_SWEEP_MAX_THREADS,
    CHECKPOINT_SPAWN_THREAD_RETENTION_DAYS,
    CHECKPOINT_STRIP_BATCH_THREADS,
    SPAWN_THREAD_PREFIX,
)
from app.constants.log_tags import LogTag
from app.db.repositories.conversations import conversation_repository
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log

# A conversation_id is normally a uuid; derived thread ids embed it verbatim
# (`executor_<conv>`, `<integration>_executor_<conv>_<runhex>`, `workflow_<conv>`,
# ...). We extract every uuid substring as a candidate owning-conversation.
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)


class _VersionPruneFreed(TypedDict):
    """What one thread's version prune deleted."""

    checkpoints: int
    writes: int
    blobs: int
    bytes: int


class OrphanSweepSummary(TypedDict):
    """What the orphan sweep found and deleted."""

    threads_total: int
    orphan_threads_deleted: int
    orphan_checkpoints_deleted: int


class SpawnSweepSummary(TypedDict):
    """What the stale spawn sweep found and deleted."""

    spawn_threads_total: int
    spawn_threads_deleted: int


class StripSummary(TypedDict):
    """What the superseded state strip deleted; bytes are uncompressed."""

    stripped_writes: int
    stripped_blobs: int
    stripped_bytes: int


class VersionPruneSummary(TypedDict):
    """What the version prune deleted across the threads it pruned."""

    threads_scanned: int
    threads_pruned: int
    threads_skipped_inflight: int
    checkpoints_deleted: int
    writes_deleted: int
    blobs_deleted: int
    bytes_estimate: int


# uuid6 counts 100ns ticks from the Gregorian calendar epoch, not the Unix one.
_GREGORIAN_EPOCH = datetime(1582, 10, 15, tzinfo=UTC)


def _thread_is_orphan(
    thread_id: str, live_all: set[str], live_uuid: set[str], live_non_uuid: list[str]
) -> bool:
    """Return True if no live conversation owns this thread.

    conversation_id is always a substring of its derived thread ids: a uuid
    conversation is caught by the uuid intersection, a non-uuid one by the
    substring scan. Extra uuids in the thread only make this more conservative
    (fewer deletions), never less safe.
    """
    candidates = set(_UUID_RE.findall(thread_id))
    if candidates & live_uuid:
        return False
    if thread_id in live_all:
        return False
    return not any(conv in thread_id for conv in live_non_uuid)


def _prune_ids_for_chain(
    checkpoint_rows: list[tuple[str, str | None, bool]],
    head_has_pending_writes: bool,
) -> list[str]:
    """Return the checkpoint ids safe to delete for one (thread, ns).

    Strict ancestors of the nearest messages snapshot on the head's parent
    chain — everything older than the seed the head reconstructs from. Empty
    when in-flight, no snapshot on the chain (a fresh thread below the first
    snapshot must replay from root), or nothing prunable.
    """
    if head_has_pending_writes or len(checkpoint_rows) < CHECKPOINT_PRUNE_MIN_CHECKPOINTS:
        return []

    parent_of: dict[str, str | None] = {}
    has_snapshot: dict[str, bool] = {}
    for checkpoint_id, parent_id, has_snap in checkpoint_rows:
        parent_of[checkpoint_id] = parent_id
        has_snapshot[checkpoint_id] = has_snap

    # Head = latest checkpoint. uuid6 ids sort lexicographically by time, which
    # matches how the saver selects the latest checkpoint for a bare thread_id.
    head = max(parent_of)

    chain: list[str] = []
    cursor: str | None = head
    seen: set[str] = set()
    while cursor is not None and cursor in parent_of and cursor not in seen:
        seen.add(cursor)
        chain.append(cursor)
        cursor = parent_of[cursor]

    snapshot_idx = next((i for i, cid in enumerate(chain) if has_snapshot[cid]), None)
    if snapshot_idx is None:
        return []
    return chain[snapshot_idx + 1 :]


async def _prune_thread_versions(
    cur: AsyncCursor[TupleRow], thread_id: str, ns: str, prune_ids: list[str]
) -> _VersionPruneFreed:
    """Delete superseded ancestor checkpoints + their writes + orphaned blobs."""
    await cur.execute(
        "DELETE FROM checkpoint_writes WHERE thread_id = %s AND checkpoint_ns = %s "
        "AND checkpoint_id = ANY(%s)",
        (thread_id, ns, prune_ids),
    )
    writes_deleted = cur.rowcount
    await cur.execute(
        "DELETE FROM checkpoints WHERE thread_id = %s AND checkpoint_ns = %s "
        "AND checkpoint_id = ANY(%s)",
        (thread_id, ns, prune_ids),
    )
    checkpoints_deleted = cur.rowcount
    # A blob is keyed by (channel, version) and shared by every checkpoint
    # referencing that version — safe to drop only once no survivor points at
    # it, so this runs after the checkpoint delete above.
    await cur.execute(
        "DELETE FROM checkpoint_blobs b WHERE b.thread_id = %s AND b.checkpoint_ns = %s "
        "AND NOT EXISTS ("
        "  SELECT 1 FROM checkpoints c"
        "  WHERE c.thread_id = b.thread_id AND c.checkpoint_ns = b.checkpoint_ns"
        "    AND c.checkpoint->'channel_versions'->>b.channel = b.version"
        ") RETURNING octet_length(blob)",
        (thread_id, ns),
    )
    blob_rows = await cur.fetchall()
    blobs_deleted = len(blob_rows)
    bytes_freed = sum(row[0] or 0 for row in blob_rows)
    return {
        "checkpoints": checkpoints_deleted,
        "writes": writes_deleted,
        "blobs": blobs_deleted,
        "bytes": bytes_freed,
    }


async def sweep_orphan_threads(
    pool: AsyncConnectionPool, checkpointer: AsyncPostgresSaver
) -> OrphanSweepSummary:
    """Delete every checkpoint thread whose conversation is gone from Postgres."""
    live_ids = await conversation_repository.all_conversation_ids()
    live_all = {str(c) for c in live_ids if c}
    live_uuid = {c for c in live_all if _UUID_RE.fullmatch(c)}
    live_non_uuid = [c for c in live_all if c not in live_uuid]

    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute("SELECT DISTINCT thread_id FROM checkpoints")
        thread_ids = [row[0] for row in await cur.fetchall()]

    orphans = [
        tid for tid in thread_ids if _thread_is_orphan(tid, live_all, live_uuid, live_non_uuid)
    ][:CHECKPOINT_ORPHAN_SWEEP_MAX_THREADS]

    checkpoints_deleted = 0
    if orphans:
        async with pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "SELECT count(*) FROM checkpoints WHERE thread_id = ANY(%s)", (orphans,)
            )
            checkpoints_deleted = cast(TupleRow, await cur.fetchone())[0]

    for tid in orphans:
        await checkpointer.adelete_thread(tid)

    return {
        "threads_total": len(thread_ids),
        "orphan_threads_deleted": len(orphans),
        "orphan_checkpoints_deleted": checkpoints_deleted,
    }


def _checkpoint_written_at(checkpoint_id: str) -> datetime | None:
    """When the saver minted this checkpoint id, or None if it cannot be read.

    checkpoints carries no timestamp column, but LangGraph mints ids with uuid6
    (langgraph.checkpoint.base.id), whose leading 60 bits are the Gregorian
    timestamp in 100ns units. The version prune below already depends on these ids
    being time-ordered; this reads the same clock rather than adding a column.
    """
    try:
        parsed = UUID(checkpoint_id)
    except (ValueError, AttributeError, TypeError):
        return None
    if parsed.version != 6:
        return None
    ticks = (parsed.fields[0] << 28) | (parsed.fields[1] << 12) | (parsed.fields[2] & 0x0FFF)
    return _GREGORIAN_EPOCH + timedelta(microseconds=ticks // 10)


def _first_checkpoint_id_at(moment: datetime) -> str:
    """Return the lowest checkpoint id minted at moment: ids sort by time, so later ones are >= it."""
    ticks = (moment - _GREGORIAN_EPOCH) // timedelta(microseconds=1) * 10
    return f"{ticks >> 28:08x}-{ticks >> 12 & 0xFFFF:04x}-6{ticks & 0x0FFF:03x}"


def _active_since() -> str:
    """Return the checkpoint id a thread's head must reach for tonight's prune and strip to visit it."""
    return _first_checkpoint_id_at(
        datetime.now(UTC) - timedelta(days=CHECKPOINT_ACTIVE_WINDOW_DAYS)
    )


async def sweep_stale_spawn_threads(
    pool: AsyncConnectionPool, checkpointer: AsyncPostgresSaver
) -> SpawnSweepSummary:
    """Delete spawned-subagent threads whose newest checkpoint has gone stale.

    Outlives its run so a sibling's approval replay can see it finished;
    HIL_APPROVAL_TIMEOUT_SECONDS caps that window, so pending writes are NOT
    spared here (unlike the version prune) — an expired-approval spawn is
    exactly the leak this collects.
    """
    cutoff = datetime.now(UTC) - timedelta(days=CHECKPOINT_SPAWN_THREAD_RETENTION_DAYS)
    async with pool.connection() as conn, conn.cursor() as cur:
        # `_` is a LIKE wildcard, so the prefix is escaped to match it literally.
        await cur.execute(
            "SELECT thread_id, MAX(checkpoint_id) FROM checkpoints "
            "WHERE thread_id LIKE %s ESCAPE '!' GROUP BY thread_id",
            (f"{SPAWN_THREAD_PREFIX.replace('_', '!_')}%",),
        )
        newest_per_thread = await cur.fetchall()

    stale = [
        thread_id
        for thread_id, newest in newest_per_thread
        if (written_at := _checkpoint_written_at(newest)) is not None and written_at < cutoff
    ][:CHECKPOINT_SPAWN_SWEEP_MAX_THREADS]

    for thread_id in stale:
        await checkpointer.adelete_thread(thread_id)

    return {
        "spawn_threads_total": len(newest_per_thread),
        "spawn_threads_deleted": len(stale),
    }


async def prune_thread_versions(pool: AsyncConnectionPool) -> VersionPruneSummary:
    """Prune superseded checkpoint versions across the busiest of the recently written threads."""
    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(
            "SELECT thread_id, checkpoint_ns, count(*) AS c FROM checkpoints "
            "GROUP BY thread_id, checkpoint_ns HAVING count(*) >= %s AND max(checkpoint_id) >= %s "
            "ORDER BY c DESC LIMIT %s",
            (
                CHECKPOINT_PRUNE_MIN_CHECKPOINTS,
                _active_since(),
                CHECKPOINT_PRUNE_MAX_THREADS_PER_RUN,
            ),
        )
        candidates = [(row[0], row[1]) for row in await cur.fetchall()]
        candidate_tids = [tid for tid, _ in candidates]

        totals: VersionPruneSummary = {
            "threads_scanned": len(candidates),
            "threads_pruned": 0,
            "threads_skipped_inflight": 0,
            "checkpoints_deleted": 0,
            "writes_deleted": 0,
            "blobs_deleted": 0,
            "bytes_estimate": 0,
        }
        if not candidate_tids:
            return totals

        await cur.execute(
            "SELECT DISTINCT thread_id, checkpoint_ns, checkpoint_id FROM checkpoint_writes "
            "WHERE thread_id = ANY(%s)",
            (candidate_tids,),
        )
        writes_by_checkpoint = {(r[0], r[1], r[2]) for r in await cur.fetchall()}

        await cur.execute(
            "SELECT c.thread_id, c.checkpoint_ns, c.checkpoint_id, c.parent_checkpoint_id, "
            "(b.type IS NOT NULL AND b.type <> %s) AS has_snapshot "
            "FROM checkpoints c "
            "LEFT JOIN checkpoint_blobs b "
            "  ON b.thread_id = c.thread_id AND b.checkpoint_ns = c.checkpoint_ns "
            " AND b.channel = %s "
            " AND b.version = c.checkpoint->'channel_versions'->>%s "
            "WHERE c.thread_id = ANY(%s)",
            (
                CHECKPOINT_EMPTY_BLOB_TYPE,
                CHECKPOINT_MESSAGES_CHANNEL,
                CHECKPOINT_MESSAGES_CHANNEL,
                candidate_tids,
            ),
        )
        rows_by_thread: dict[tuple[str, str], list[tuple[str, str | None, bool]]] = {}
        for tid, ns, cid, parent, has_snap in await cur.fetchall():
            rows_by_thread.setdefault((tid, ns), []).append((cid, parent, has_snap))

        for tid, ns in candidates:
            rows = rows_by_thread.get((tid, ns), [])
            if not rows:
                continue
            head = max(cid for cid, _, _ in rows)
            head_inflight = (tid, ns, head) in writes_by_checkpoint
            prune_ids = _prune_ids_for_chain(rows, head_inflight)
            if not prune_ids:
                if head_inflight:
                    totals["threads_skipped_inflight"] += 1
                continue
            result: _VersionPruneFreed = await _prune_thread_versions(cur, tid, ns, prune_ids)
            totals["threads_pruned"] += 1
            totals["checkpoints_deleted"] += result["checkpoints"]
            totals["writes_deleted"] += result["writes"]
            totals["blobs_deleted"] += result["blobs"]
            totals["bytes_estimate"] += result["bytes"]
            # Commit each thread's prune independently: one big transaction across
            # the whole batch would roll back every earlier thread on a single
            # failure and hold row locks for the full run.
            await conn.commit()

        return totals


# live = the checkpoints a thread resumes from: its head, plus the parent whose
# __pregel_tasks writes the saver reads as pending sends for a pre-v4 head.
_STRIP_SUPERSEDED_SQL = """
WITH live AS (
    SELECT c.thread_id, c.checkpoint_ns, c.checkpoint_id, c.parent_checkpoint_id
    FROM checkpoints c
    WHERE c.thread_id = ANY(%(threads)s)
      AND c.checkpoint_id = (
          SELECT max(h.checkpoint_id) FROM checkpoints h
          WHERE h.thread_id = c.thread_id AND h.checkpoint_ns = c.checkpoint_ns
      )
),
writes AS (
    DELETE FROM checkpoint_writes w
    WHERE w.thread_id = ANY(%(threads)s) AND w.channel <> %(delta_channel)s
      AND NOT EXISTS (
          SELECT 1 FROM live l
          WHERE l.thread_id = w.thread_id AND l.checkpoint_ns = w.checkpoint_ns
            AND w.checkpoint_id IN (l.checkpoint_id, l.parent_checkpoint_id)
      )
    RETURNING octet_length(w.blob) AS size
),
blobs AS (
    DELETE FROM checkpoint_blobs b
    WHERE b.thread_id = ANY(%(threads)s) AND b.channel <> %(delta_channel)s
      AND NOT EXISTS (
          SELECT 1 FROM live l
          JOIN checkpoints c
            ON c.thread_id = l.thread_id AND c.checkpoint_ns = l.checkpoint_ns
           AND c.checkpoint_id IN (l.checkpoint_id, l.parent_checkpoint_id)
          WHERE c.thread_id = b.thread_id AND c.checkpoint_ns = b.checkpoint_ns
            AND c.checkpoint->'channel_versions'->>b.channel = b.version
      )
    RETURNING octet_length(b.blob) AS size
)
SELECT (SELECT count(*) FROM writes),
       (SELECT count(*) FROM blobs),
       (SELECT coalesce(sum(size), 0) FROM writes) + (SELECT coalesce(sum(size), 0) FROM blobs)
"""


async def strip_superseded_state(pool: AsyncConnectionPool) -> StripSummary:
    """Delete the non-messages writes and blobs no recently written thread's head or head's parent uses."""
    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(
            "SELECT thread_id FROM checkpoints GROUP BY thread_id "
            "HAVING max(checkpoint_id) >= %s ORDER BY thread_id",
            (_active_since(),),
        )
        thread_ids = [row[0] for row in await cur.fetchall()]

    totals = StripSummary(stripped_writes=0, stripped_blobs=0, stripped_bytes=0)
    for start in range(0, len(thread_ids), CHECKPOINT_STRIP_BATCH_THREADS):
        params = {
            "threads": thread_ids[start : start + CHECKPOINT_STRIP_BATCH_THREADS],
            "delta_channel": CHECKPOINT_MESSAGES_CHANNEL,
        }
        async with pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(_STRIP_SUPERSEDED_SQL, params)
            writes, blobs, size = cast(TupleRow, await cur.fetchone())
            await conn.commit()
        totals["stripped_writes"] += writes
        totals["stripped_blobs"] += blobs
        totals["stripped_bytes"] += size
    return totals


async def prune_checkpoint_versions(_ctx: ArqJobContext) -> str:
    """Nightly: sweep orphaned and stale-spawn threads, prune versions, strip superseded state."""

    manager = await get_checkpointer_manager()
    pool = manager.get_pool()
    checkpointer = manager.get_checkpointer()

    orphan: OrphanSweepSummary = await sweep_orphan_threads(pool, checkpointer)
    spawn: SpawnSweepSummary = await sweep_stale_spawn_threads(pool, checkpointer)
    prune: VersionPruneSummary = await prune_thread_versions(pool)
    strip: StripSummary = await strip_superseded_state(pool)

    summary = {**orphan, **spawn, **prune, **strip}
    log.set(checkpoint_retention=summary)
    log.info(f"{LogTag.WORKER} checkpoint retention swept + pruned", **summary)
    return (
        f"orphans={orphan['orphan_threads_deleted']} "
        f"stale_spawns={spawn['spawn_threads_deleted']} "
        f"pruned_threads={prune['threads_pruned']} "
        f"checkpoints_deleted={orphan['orphan_checkpoints_deleted'] + prune['checkpoints_deleted']} "
        f"bytes_estimate={prune['bytes_estimate'] + strip['stripped_bytes']}"
    )
