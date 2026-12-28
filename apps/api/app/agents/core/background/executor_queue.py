"""Per-conversation executor busy-lock mechanics and detached-run materialization.

One executor runs per conversation at a time, guarded by the
executor:busy:{conversation_id} Redis lock. Work that arrives while the lock is
held is not deferred — it goes to the conversation's inbox and the live run
absorbs it (see executor_channel). There is no queue of pending runs.

What remains here is the lock itself and prepare_run_from_item, which
materializes a DETACHED run that owns its own stream rather than sharing a comms
turn's. deliver_to_executor and the inbox wake are its consumers.
Preparing is this module's job, spawning the runner's — the one-way dependency (runner -> queue) that keeps the import graph acyclic.
"""

import asyncio
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, cast
from uuid import uuid4

from redis.exceptions import WatchError

from app.agents.core.background.executor_progress import drop_progress, progress_key
from app.agents.core.background.session import (
    ExecutorRun,
    RunIdentity,
    RunKind,
    create_session,
)
from app.constants.cache import (
    EXECUTOR_ALIVE_BEAT_SECONDS,
    EXECUTOR_ALIVE_GIVE_UP_SECONDS,
    EXECUTOR_ALIVE_PREFIX,
    EXECUTOR_ALIVE_TASK_NAME,
    EXECUTOR_ALIVE_TTL,
    EXECUTOR_BUSY_PREFIX,
    EXECUTOR_BUSY_TTL,
    EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS,
)
from app.constants.log_tags import LogTag
from app.core.shutdown_signal import shutdown_requested
from app.db.redis import redis_cache
from app.models.agent_models import (
    CONFIGURABLE_OWNED_KEYS,
    CONFIGURABLE_RUN_SCOPED_KEYS,
    AgentConfigurable,
    ExecutorRunItem,
)
from app.models.executor_activity_models import ExecutorActivity, ExecutorActivitySnapshot
from app.utils.general_utils import is_json_safe
from app.utils.liveness import keep_proving
from shared.py.wide_events import current_workflow_execution_id, log

# Cosmetic prefix for queued stream ids — kept for log greppability only.
# The run kind is carried explicitly on ExecutorRun, never parsed from the id.
QUEUED_STREAM_ID_PREFIX = "queued_"


@dataclass(frozen=True)
class PreparedQueuedTask:
    """A queued task popped and fully prepared for spawning."""

    run: ExecutorRun
    task: str
    configurable: AgentConfigurable


# ── Busy lock ────────────────────────────────────────────────────────


class LockState(StrEnum):
    """Who currently holds the per-conversation executor busy lock."""

    OURS = "ours"
    FREE = "free"
    FOREIGN = "foreign"


def build_lock_value(stream_id: str | None, task_id: str) -> str:
    """Build 'stream_id:task_id' lock value for the executor busy key."""
    return f"{stream_id or ''}:{task_id}"


def parse_lock_value(lock_value: str) -> tuple[str, str]:
    """Parse 'stream_id:task_id' from the executor busy lock value."""
    if ":" in lock_value:
        stream_id, task_id = lock_value.split(":", 1)
        return stream_id, task_id
    return lock_value, ""


async def try_acquire_lock(lock_key: str, lock_value: str) -> bool:
    """Atomically acquire the executor lock via SET NX.

    Returns True if the lock was acquired, False if already held.
    Falls back to True (allow execution) if Redis is unavailable.
    """
    if not redis_cache.client:
        return True
    return bool(
        await redis_cache.client.set(
            lock_key,
            lock_value,
            ex=EXECUTOR_BUSY_TTL,
            nx=True,
        ),
    )


async def break_holder_lock(conversation_id: str, expected_value: str) -> bool:
    """Delete the busy lock only while it still carries expected_value.

    Compare-and-delete under WATCH: a live run that re-acquired between the read
    and the delete changes the value, so the delete aborts instead of stranding
    it. Returns whether the lock is gone; falls back to False when Redis is down.
    """
    if not redis_cache.client:
        return False
    lock_key = f"{EXECUTOR_BUSY_PREFIX}{conversation_id}"
    async with redis_cache.client.pipeline() as pipe:
        await pipe.watch(lock_key)
        if await pipe.get(lock_key) != expected_value:
            return False
        pipe.multi()
        pipe.delete(lock_key)
        try:
            await pipe.execute()
        except WatchError:
            return False
    await drop_progress(conversation_id, expected_value)
    return True


async def get_lock_state(
    conversation_id: str, stream_id: str | None, task_id: str | None
) -> LockState:
    """Classify the busy lock relative to this run: OURS, FREE, or FOREIGN.

    OURS carries this run's value; FREE has no lock (reclaim only via NX);
    FOREIGN means a newer run owns it and a stale finalize must not touch it.
    Redis-unavailable degrades to OURS, the pre-ownership-check behavior.
    """
    if not redis_cache.client:
        return LockState.OURS
    holder = await get_lock_holder(conversation_id)
    if holder is None:
        return LockState.FREE
    if holder == build_lock_value(stream_id, task_id or ""):
        return LockState.OURS
    return LockState.FOREIGN


async def get_lock_holder(conversation_id: str) -> str | None:
    """Return the busy lock's current value, or None when no run holds it (or Redis is down)."""
    if not redis_cache.client:
        return None
    raw = await redis_cache.client.get(f"{EXECUTOR_BUSY_PREFIX}{conversation_id}")
    return None if raw is None else decode_raw_item(raw)


def _alive_key(conversation_id: str, lock_value: str) -> str:
    """Key a holder's liveness by its task id, so whoever knows only the task can ask whether it runs."""
    task_id = parse_lock_value(lock_value)[1]
    return f"{EXECUTOR_ALIVE_PREFIX}{conversation_id}:{task_id or lock_value}"


async def hold_run_alive(
    conversation_id: str, lock_value: str, ttl_seconds: int = EXECUTOR_ALIVE_TTL
) -> None:
    """Say the holder named lock_value lives, for ttl_seconds: what tells a busy lock from a dead one.

    The holder's progress record lives exactly as long; EXPIRE leaves one not written yet absent.
    """
    await redis_cache.client.set(
        _alive_key(conversation_id, lock_value), lock_value, ex=ttl_seconds
    )
    await redis_cache.client.expire(progress_key(conversation_id, lock_value), ttl_seconds)


async def keep_alive(conversation_id: str, lock_value: str) -> asyncio.Task[None]:
    """Hold lock_value's liveness now and renew it until the returned task is cancelled or the holder ends.

    The one liveness contract: whatever holds the busy lock keeps this running for as long
    as it holds it, so a holder whose process died stops renewing. The calling task is the
    holder: if its liveness cannot be written in time, it is cancelled before the key can
    lapse and another run take the conversation.
    """
    await hold_run_alive(conversation_id, lock_value)

    async def renew() -> bool:
        await hold_run_alive(conversation_id, lock_value)
        # The lock's own TTL is only the crash net: a run past it would read as ended and a
        # second run could take the thread. Dead detection stays sound, since a holder's
        # liveness lapses EXECUTOR_ALIVE_TTL after its last beat.
        await extend_lock_held_by(conversation_id, lock_value, EXECUTOR_BUSY_TTL)
        return True

    return keep_proving(
        renew,
        every=EXECUTOR_ALIVE_BEAT_SECONDS,
        give_up_after=EXECUTOR_ALIVE_GIVE_UP_SECONDS,
        name=EXECUTOR_ALIVE_TASK_NAME,
        what="executor",
        context={"conversation_id": conversation_id, "holder": lock_value},
    )


async def finish_while_alive(alive: asyncio.Task[None], finish: Awaitable[None]) -> None:
    """Await a run's finish with its liveness still held, and end the liveness only once it returns or raises.

    Work still live with no liveness is what the sweep calls lost. The finish outlasts one cancel by a
    beat that gave up, and every cancel of a stopping process, whose drain waits for it. Any other
    cancel, a deadline or an abort, stops it once its cleanup has run.
    """
    beating = not alive.done()
    running = cast("asyncio.Task[object]", asyncio.current_task())  # pragma: no mutate
    cancels_before = running.cancelling()
    saving = asyncio.ensure_future(finish)
    try:
        while True:
            try:
                await asyncio.shield(saving)
                return
            except asyncio.CancelledError:
                # Only a beat that gave up, alone and once, is taken: any other cancel beside it still stops the finish.
                beat_only = running.cancelling() == cancels_before + 1
                gave_up = beating and beat_only and alive.done() and not alive.cancelled()
                if saving.done() or not (gave_up or shutdown_requested().is_set()):
                    # Its own cleanup (handing on late work) still runs before the cancel goes on.
                    saving.cancel()
                    await asyncio.wait({saving})
                    raise
                beating = False  # pragma: no mutate — read only as truthiness
                while running.cancelling() > cancels_before:
                    running.uncancel()
    finally:
        alive.cancel()


async def _holder_is_dead(conversation_id: str, holder: str) -> bool:
    """Dead takes evidence: the holder's liveness lapsed, and the lock is older than a holder takes to start renewing it."""
    if await redis_cache.client.exists(_alive_key(conversation_id, holder)):
        return False
    remaining = await redis_cache.client.ttl(f"{EXECUTOR_BUSY_PREFIX}{conversation_id}")
    # Every lock this code takes expires: one without a TTL has no age to judge it by.
    return remaining >= 0 and EXECUTOR_BUSY_TTL - remaining >= EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS


async def read_executor_activity(conversation_id: str) -> ExecutorActivitySnapshot:
    """Read whether an executor run is really working this conversation, without changing anything."""
    holder = await get_lock_holder(conversation_id)
    if holder is None:
        return ExecutorActivitySnapshot(ExecutorActivity.IDLE)
    _, task_id = parse_lock_value(holder)
    if await _holder_is_dead(conversation_id, holder):
        return ExecutorActivitySnapshot(ExecutorActivity.DEAD, task_id, holder)
    return ExecutorActivitySnapshot(ExecutorActivity.RUNNING, task_id, holder)


async def reclaim_dead_lock(conversation_id: str) -> bool:
    """Free a busy lock whose holder died with its process; return whether no run holds the lock now.

    Compare-and-delete, so a live re-acquire stands.
    """
    holder = await get_lock_holder(conversation_id)
    if holder is None:
        return True
    if not await _holder_is_dead(conversation_id, holder):
        return False
    log.warning(
        f"{LogTag.AGENT} Reclaimed the busy lock of an executor run that died",
        conversation_id=conversation_id,
        holder=holder,
    )
    return await break_holder_lock(conversation_id, holder)


async def claim_conversation(
    conversation_id: str, lock_value: str, *, taking_over: str | None = None
) -> bool:
    """Take the busy lock for lock_value unless a live run holds it; a dead holder's lock is reclaimed first.

    taking_over names a paused run's kept lock: it passes to lock_value in one step, so no other
    run can take the conversation between the two.
    """
    lock_key = f"{EXECUTOR_BUSY_PREFIX}{conversation_id}"
    if taking_over is not None and await _hand_over_lock(lock_key, taking_over, lock_value):
        return True
    if await try_acquire_lock(lock_key, lock_value):
        return True
    return await reclaim_dead_lock(conversation_id) and await try_acquire_lock(lock_key, lock_value)


async def _hand_over_lock(lock_key: str, held: str, lock_value: str) -> bool:
    """Replace the lock's value held with lock_value atomically; False when held no longer holds it."""
    async with redis_cache.client.pipeline() as pipe:
        await pipe.watch(lock_key)
        if await pipe.get(lock_key) != held:
            return False
        pipe.multi()
        pipe.set(lock_key, lock_value, ex=EXECUTOR_BUSY_TTL)
        try:
            await pipe.execute()
        except WatchError:
            return False
    return True


async def release_lock_if_owned(
    conversation_id: str, stream_id: str | None, task_id: str | None
) -> None:
    """Delete the busy lock only while this run still owns it.

    Unconditional deletion let a stale run's finalize free a lock a NEWER run
    had acquired, enabling concurrent executors in one conversation. The
    get-compare-delete here is not atomic but closes the deterministic case.
    """
    if await get_lock_state(conversation_id, stream_id, task_id) is LockState.OURS:
        await redis_cache.delete(f"{EXECUTOR_BUSY_PREFIX}{conversation_id}")
        await drop_progress(conversation_id, build_lock_value(stream_id, task_id or ""))


async def extend_lock_held_by(conversation_id: str, lock_value: str, ttl_seconds: int) -> bool:
    """Re-arm the busy lock's TTL only while lock_value holds it; never re-creates a freed lock."""
    if not redis_cache.client:
        return False
    if await get_lock_holder(conversation_id) != lock_value:
        return False
    return bool(
        await redis_cache.client.expire(f"{EXECUTOR_BUSY_PREFIX}{conversation_id}", ttl_seconds)
    )


def decode_raw_item(raw: bytes | memoryview | str) -> str:
    """Decode a raw Redis list item to a string."""
    if isinstance(raw, str):
        return raw
    return bytes(raw).decode()


# ── Pop + prepare ────────────────────────────────────────────────────


def build_run_item(
    *,
    task: str,
    configurable: AgentConfigurable,
    identity: RunIdentity,
    workflow_execution_id: str | None = None,
    paused_stream_id: str | None = None,
) -> ExecutorRunItem:
    """Build the one serialized run-context shape the queue and HIL resume store write.

    Read back by prepare_run_from_item; add fields here, not at the write sites,
    or a resumed run silently drops what a queued run keeps. workflow_execution_id
    defaults to the execution in flight on the caller's wide event.
    """
    return {
        "task": task,
        "task_id": identity.task_id,
        "configurable": safe_configurable(configurable),
        "conversation_id": identity.conversation_id,
        "user_message_id": identity.user_message_id,
        "bot_message_id": identity.bot_message_id,
        "workflow_execution_id": workflow_execution_id or current_workflow_execution_id(),
        "dispatched_at": identity.dispatched_at.isoformat(),
        "resumes": identity.resumes,
        "paused_stream_id": paused_stream_id,
    }


def safe_configurable(configurable: AgentConfigurable) -> AgentConfigurable:
    """Return the serializable subset of a configurable, safe to persist and rebuild from.

    The GAIA-owned keys minus the run-scoped ones. A declared key holding an
    unserializable value is dropped with a WARNING, never silently — silent
    dropping is how a queued run quietly stopped being the run the user started.
    """
    kept: dict[str, Any] = {}
    for key, value in configurable.items():
        if key not in CONFIGURABLE_OWNED_KEYS or key in CONFIGURABLE_RUN_SCOPED_KEYS:
            continue
        if not is_json_safe(value):
            log.warning(
                f"{LogTag.AGENT} Dropping unserializable configurable key from a queued run",
                configurable_key=key,
                value_type=type(value).__name__,
            )
            continue
        kept[key] = value
    return cast(AgentConfigurable, kept)


async def prepare_run_from_item(
    conversation_id: str, item: ExecutorRunItem
) -> PreparedQueuedTask | None:
    """Claim the busy lock and prepare a fresh run+stream from a stored item.

    Every detached run starts here, so this is the single place the conversation
    is claimed and the run's stream is minted. None means a live run holds the conversation.
    """
    if not redis_cache.client:
        return None

    task = item.get("task", "")
    task_id = item.get("task_id")
    queued_user_message_id = item.get("user_message_id")
    queued_bot_message_id = item.get("bot_message_id")
    configurable: AgentConfigurable = item.get("configurable") or {}

    queued_stream_id = f"{QUEUED_STREAM_ID_PREFIX}{uuid4()}"

    lock_value = build_lock_value(queued_stream_id, task_id or "")
    paused_stream_id = item.get("paused_stream_id")
    paused_lock = (
        None if paused_stream_id is None else build_lock_value(paused_stream_id, task_id or "")
    )
    if not await claim_conversation(conversation_id, lock_value, taking_over=paused_lock):
        log.info(
            f"{LogTag.AGENT} Conversation already has a running executor; no run started",
            conversation_id=conversation_id,
        )
        return None

    # Equivalent under mutation: session.kind is only read as `is RunKind.LIVE` (hil/bridge).
    session = create_session(queued_stream_id, RunKind.QUEUED)  # pragma: no mutate
    session.executor_spawned = True

    configurable = {**configurable, "stream_id": queued_stream_id}
    stored_dispatch = item.get("dispatched_at")
    run = ExecutorRun.from_configurable(
        configurable,
        identity=RunIdentity(
            stream_id=queued_stream_id,
            conversation_id=conversation_id,
            kind=RunKind.QUEUED,
            task_id=task_id,
            user_message_id=queued_user_message_id,
            bot_message_id=queued_bot_message_id,
            # An item stored before dispatch times were kept is dispatched now.
            dispatched_at=(
                datetime.fromisoformat(stored_dispatch) if stored_dispatch else datetime.now(UTC)
            ),
            resumes=item.get("resumes", False),
        ),
        workflow_execution_id=item.get("workflow_execution_id"),
    )
    return PreparedQueuedTask(run=run, task=task, configurable=configurable)


async def run_is_lost(conversation_id: str, task_id: str) -> bool:
    """Return whether no live process runs task_id, whatever stream id its run carries.

    A run's liveness outlasts its finalize, so a run that just ended is never lost.
    """
    if await redis_cache.client.exists(
        _alive_key(conversation_id, build_lock_value(None, task_id))
    ):
        return False
    holder = await get_lock_holder(conversation_id)
    if holder is None or parse_lock_value(holder)[1] != task_id:
        return True
    return await _holder_is_dead(conversation_id, holder)
