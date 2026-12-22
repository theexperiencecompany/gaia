"""Coalescing window for integration trigger events.

Composio's GMAIL_NEW_GMAIL_MESSAGE fires once per message, not once per poll,
so dispatching a run per event turns a busy inbox into 56 runs in three
minutes, each paying the agent's fixed ~53k-token prompt into a cold cache.

Events accumulate in a Redis list while a single deferred ARQ job is in
flight for their owner; when it runs it drains the whole list into one batch.
ARQ's _job_id dedup collapses the fan-out: later events in the window are
rejected as duplicate enqueues and survive only as buffered payloads.

The mechanics are owner-agnostic: a BatchDrainJob names the run that drains a
list, and workflows and tracked todos each supply their own. Only workflow
triggers with a declared poll interval coalesce — a meeting reminder delayed
by its window is a missed meeting.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
import json
import math
from typing import TypedDict
from uuid import uuid4

from redis.exceptions import RedisError

from app.constants.log_tags import LogTag
from app.constants.trigger_gates import QUIET_HOURS_CONTEXT_KEY
from app.constants.triggers import PER_EMAIL_TRIGGER_NAMES
from app.constants.workflows import EXECUTE_WORKFLOW_TASK
from app.db.redis import AsyncRedisCommands, redis_cache
from app.models.trigger_configs import GmailPollInboxConfig
from app.models.trigger_gate_models import QuietHoursHold
from app.models.workflow_models import TriggerConfig
from app.utils.occurrence import occurrence_stamp
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.wide_events import log

# One list per workflow holding the JSON payloads awaiting their batched run.
TRIGGER_BATCH_KEY = "trigger_batch:{workflow_id}"
# How many runs in a row have failed and given this batch's events back.
TRIGGER_BATCH_RETURNS_KEY = "{batch_key}:returns"
# Each retry costs the user a run, and a run that failed three times will fail again.
MAX_TRIGGER_BATCH_RETURNS = 2
# The drain at the end of one night's quiet hours, so every path that defers to it is one job.
TRIGGER_BATCH_HELD_JOB_ID = "trigger_batch:{workflow_id}:held:{until}"


# Most events one batched run will carry. A run that swallowed an entire backlog
# would blow the per-request token ceiling and fail wholesale, so the newest
# events win and the overflow is logged rather than silently dropped.
MAX_TRIGGER_BATCH_EVENTS = 50

# The buffer must outlive its own deferred job even when the worker lags — a
# 1-minute window's 4x TTL still lost a batch to a 268s worker outage. The
# floor keeps short windows restart-proof; the multiplier bounds long ones.
TRIGGER_BATCH_TTL_MULTIPLIER = 4
TRIGGER_BATCH_TTL_FLOOR_SECONDS = 60 * 60

# Window for per-email triggers with no declared interval. Daily, deliberately:
# everything built on them is digest-shaped, and one free-tier run costs the
# whole free daily budget.
PER_EMAIL_FALLBACK_WINDOW_SECONDS = 24 * 60 * 60


class BatchDrainKwargs(TypedDict, total=False):
    """The keyword arguments a drain job's task takes; named, so none can shadow an enqueue control."""

    trigger_window: int


@dataclass(frozen=True)
class BatchDrainJob:
    """The ARQ job that drains a batch; its job_id is what dedupes a window's enqueues."""

    function: str
    args: tuple[object, ...]
    job_id: str
    kwargs: BatchDrainKwargs = field(default_factory=BatchDrainKwargs)


def coalesce_window_seconds(trigger_config: TriggerConfig) -> int:
    """Seconds to batch this trigger's events over, or 0 to fire immediately.

    A poll trigger's window IS its configured interval, so "polls your inbox
    every N minutes" finally describes what the workflow does. The account-level
    per-email triggers declare no interval at all, so they get the daily fallback
    — they fire once per email, which is never a cadence anyone chose.
    """
    trigger_data = trigger_config.trigger_data
    if isinstance(trigger_data, GmailPollInboxConfig):
        return trigger_data.interval * 60
    if trigger_config.trigger_name in PER_EMAIL_TRIGGER_NAMES:
        return PER_EMAIL_FALLBACK_WINDOW_SECONDS
    return 0


def _batch_ttl_seconds(window_seconds: int) -> int:
    return max(window_seconds * TRIGGER_BATCH_TTL_MULTIPLIER, TRIGGER_BATCH_TTL_FLOOR_SECONDS)


async def _keep_batch(client: AsyncRedisCommands, batch_key: str, window_seconds: int) -> None:
    """Renew a batch for another window, with its count of failed runs, which must not lapse first."""
    ttl = _batch_ttl_seconds(window_seconds)
    await client.expire(batch_key, ttl)
    await client.expire(TRIGGER_BATCH_RETURNS_KEY.format(batch_key=batch_key), ttl)


async def buffer_batch_event(
    batch_key: str,
    data: Mapping[str, object],
    window_seconds: int,
    drain: BatchDrainJob,
    log_fields: Mapping[str, str],
) -> bool:
    """Add one event to a batch and ensure its drain run is scheduled window_seconds out.

    Returns False when the batch is unreachable, so the caller can fall back to
    dispatching immediately — a burst of runs is bad, but silently losing the
    user's triggers is worse.
    """
    client = redis_cache.redis
    if client is None:
        log.warning(
            f"{LogTag.TRIGGER} Redis unavailable — trigger event cannot be batched", **log_fields
        )
        return False

    try:
        buffered = await client.rpush(batch_key, json.dumps(data, default=str))
        if buffered > MAX_TRIGGER_BATCH_EVENTS:
            await client.ltrim(batch_key, -MAX_TRIGGER_BATCH_EVENTS, -1)
            log.warning(
                f"{LogTag.TRIGGER} Trigger batch full — oldest events dropped",
                **log_fields,
                dropped_count=buffered - MAX_TRIGGER_BATCH_EVENTS,
                max_batch=MAX_TRIGGER_BATCH_EVENTS,
            )
        await client.expire(batch_key, _batch_ttl_seconds(window_seconds))
    except RedisError as exc:
        # Same degradation as a missing client: the caller dispatches immediately.
        # If the rpush landed before the failure the event may ALSO ride a later
        # batch — a rare duplicate is the right trade against dropping it.
        log.warning(
            f"{LogTag.TRIGGER} Redis write failed — trigger event cannot be batched",
            **log_fields,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return False

    # While the drain run is queued or executing, every further event's enqueue is
    # deduped away on its job id and rides the buffer. `keep_result = 0`
    # (WorkerSettings) frees the id when the run ends, opening a fresh window.
    try:
        pool = await RedisPoolManager.get_pool()
        job = await enqueue_worker_job(
            pool,
            drain.function,
            *drain.args,
            _job_id=drain.job_id,
            _defer_by=window_seconds,
            **drain.kwargs,
        )
    except Exception as exc:
        # Buffered but nothing scheduled to drain it — without the fallback it
        # sits until the next event or expires unprocessed. Same duplicate trade
        # as the Redis-write failure above.
        log.warning(
            f"{LogTag.TRIGGER} Batch run scheduling failed — dispatching event immediately",
            **log_fields,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return False

    log.info(
        f"{LogTag.TRIGGER} Trigger event buffered for batched run",
        **log_fields,
        buffered_count=min(buffered, MAX_TRIGGER_BATCH_EVENTS),
        window_seconds=window_seconds,
        scheduled_run=job is not None,
    )
    return True


async def buffer_trigger_event(
    workflow_id: str,
    user_id: str,
    data: Mapping[str, object],
    window_seconds: int,
    context: Mapping[str, object],
) -> bool:
    """Add one event to the workflow's batch; the workflow itself is the drain run."""
    key = TRIGGER_BATCH_KEY.format(workflow_id=workflow_id)
    return await buffer_batch_event(
        key,
        data,
        window_seconds,
        BatchDrainJob(
            function=EXECUTE_WORKFLOW_TASK,
            args=(workflow_id, {**context, "trigger_batch_key": key}),
            job_id=f"trigger_batch:{workflow_id}",
        ),
        {"workflow_id": workflow_id, "user_id": user_id},
    )


def _held_drain(workflow_id: str, until: datetime, context: Mapping[str, object]) -> BatchDrainJob:
    """Name the run that drains a workflow's batch when the user's quiet hours end, until."""
    # Unmutated: the stamp's kind is a StrEnum, equal to its value in either mode.
    stamp = QuietHoursHold().model_dump(mode="json")  # pragma: no mutate
    return BatchDrainJob(
        function=EXECUTE_WORKFLOW_TASK,
        args=(
            workflow_id,
            {
                **context,
                "trigger_batch_key": TRIGGER_BATCH_KEY.format(workflow_id=workflow_id),
                QUIET_HOURS_CONTEXT_KEY: stamp,
            },
        ),
        job_id=TRIGGER_BATCH_HELD_JOB_ID.format(
            workflow_id=workflow_id, until=occurrence_stamp(until)
        ),
    )


def _seconds_until(moment: datetime) -> int:
    # Round up: a truncated sub-second delay becomes 0 and the drain runs before
    # its moment, re-enqueuing its own held job id and stranding the batch.
    return max(math.ceil((moment - datetime.now(UTC)).total_seconds()), 0)


async def hold_trigger_event(
    workflow_id: str,
    user_id: str,
    data: Mapping[str, object],
    until: datetime,
    context: Mapping[str, object],
) -> bool:
    """Add one held event to the workflow's batch, which drains at until whenever its window ends."""
    return await buffer_batch_event(
        TRIGGER_BATCH_KEY.format(workflow_id=workflow_id),
        data,
        _seconds_until(until),
        _held_drain(workflow_id, until, context),
        {"workflow_id": workflow_id, "user_id": user_id},
    )


async def hold_trigger_batch(
    workflow_id: str, until: datetime, context: Mapping[str, object]
) -> bool:
    """Move the drain of everything the workflow's batch holds to until, keeping the batch that long.

    Returns False when the batch is unreachable, so the fire meets the same outage at its drain.
    """
    client = redis_cache.redis
    if client is None:
        log.warning(
            f"{LogTag.TRIGGER} Redis unavailable — trigger batch cannot be held",
            workflow_id=workflow_id,
        )
        return False
    defer_seconds = _seconds_until(until)
    await _keep_batch(client, TRIGGER_BATCH_KEY.format(workflow_id=workflow_id), defer_seconds)
    drain = _held_drain(workflow_id, until, context)
    pool = await RedisPoolManager.get_pool()
    await enqueue_worker_job(
        pool, drain.function, *drain.args, _job_id=drain.job_id, _defer_by=defer_seconds
    )
    log.info(
        f"{LogTag.TRIGGER} Trigger batch held until the user's quiet hours end",
        workflow_id=workflow_id,
        held_until=until.isoformat(),
    )
    return True


async def drain_trigger_batch(batch_key: str) -> list[dict[str, object]] | None:
    """Take every buffered event for this batch, leaving the key empty.

    Read-and-delete in one transaction so events arriving mid-drain open the
    next window instead of being lost to a run that already built its prompt.
    Returns None when Redis is unavailable, rather than a false drained-empty.
    """
    client = redis_cache.redis
    if client is None:
        log.warning(f"{LogTag.TRIGGER} Redis unavailable — trigger batch cannot be drained")
        return None

    async with client.pipeline(transaction=True) as pipe:
        pipe.lrange(batch_key, 0, -1)
        pipe.delete(batch_key)
        raw_events, _ = await pipe.execute()

    events: list[dict[str, object]] = []
    for raw in raw_events:
        try:
            events.append(json.loads(raw))
        except ValueError:
            log.warning(
                f"{LogTag.TRIGGER} Discarding unparseable buffered trigger event",
                batch_key=batch_key,
            )
    return events


async def give_back_trigger_batch(
    batch_key: str, events: Sequence[Mapping[str, object]], window_seconds: int
) -> bool:
    """Put a failed run's events back ahead of newer ones, for the next run to carry.

    Returns False, dropping them, once MAX_TRIGGER_BATCH_RETURNS runs in a row have failed.
    """
    returns_key = TRIGGER_BATCH_RETURNS_KEY.format(batch_key=batch_key)
    client = redis_cache.client
    ttl = _batch_ttl_seconds(window_seconds)
    if await client.incr(returns_key) > MAX_TRIGGER_BATCH_RETURNS:
        await client.delete(returns_key)
        return False
    async with client.pipeline(transaction=True) as pipe:  # pragma: no mutate
        pipe.lpush(batch_key, *(json.dumps(event) for event in reversed(events)))
        pipe.ltrim(batch_key, -MAX_TRIGGER_BATCH_EVENTS, -1)
        pipe.expire(batch_key, ttl)
        pipe.expire(returns_key, ttl)
        await pipe.execute()
    return True


async def forget_trigger_batch_returns(batch_key: str) -> None:
    """Restart the count of failed runs in a row, after one that dealt with its events."""
    await redis_cache.client.delete(TRIGGER_BATCH_RETURNS_KEY.format(batch_key=batch_key))


async def schedule_drain_if_refilled(
    batch_key: str,
    window_seconds: int,
    drain: BatchDrainJob,
    log_fields: Mapping[str, str],
) -> bool:
    """Schedule a follow-up drain when events landed while the current run held the batch.

    An event arriving mid-run buffers fine, but its enqueue is rejected — the
    run's job id is still occupied — so without this it would sit stranded
    until the next event. Called by the worker when a run ends.
    """
    client = redis_cache.redis
    if client is None or await client.llen(batch_key) == 0:
        return False

    # Renew the buffer's TTL alongside the new job: an owner rescheduled over and
    # over (budget wall all day on a short window) would otherwise see the buffer's
    # original TTL expire mid-cycle, silently dropping the events it exists to drain.
    await _keep_batch(client, batch_key, window_seconds)

    pool = await RedisPoolManager.get_pool()
    await enqueue_worker_job(
        pool,
        drain.function,
        *drain.args,
        _job_id=drain.job_id,
        _defer_by=window_seconds,
        **drain.kwargs,
    )
    log.info(
        f"{LogTag.TRIGGER} Trigger batch refilled mid-run — follow-up run scheduled",
        **log_fields,
        window_seconds=window_seconds,
    )
    return True


async def reschedule_if_refilled(
    workflow_id: str, batch_key: str, window_seconds: int, context: Mapping[str, object]
) -> bool:
    """Schedule the workflow's follow-up run under a fresh id; this run still holds its own."""
    return await schedule_drain_if_refilled(
        batch_key,
        window_seconds,
        BatchDrainJob(
            function=EXECUTE_WORKFLOW_TASK,
            args=(
                workflow_id,
                {
                    **{k: v for k, v in context.items() if k != "trigger_data"},
                    "trigger_batch_key": batch_key,
                },
            ),
            job_id=f"trigger_batch:{workflow_id}:refill:{uuid4().hex[:12]}",
        ),
        {"workflow_id": workflow_id},
    )
