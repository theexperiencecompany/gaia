"""The registry of a conversation's currently-running subagents.

While a subagent runs, the executor needs a stable, addressable handle for it —
to steer it (message_subagent) or stop it (cancel_subagent). This is that
handle: a Redis hash keyed by conversation_id whose fields are subagent ids, so
the executor can enumerate exactly what is live and address one by id.

Claiming a run also claims its checkpoint thread, so one thread never carries two
live runs. Claimed when a run starts, released when it ends — running only. One
that ended unfinished waits in UnfinishedSubagents; resume_subagent claims it again.
"""

from collections.abc import Collection
from dataclasses import asdict
import json

from app.agents.core.background.run_stop import request_stop, stop_requested
from app.agents.core.background.subagent_channel import SubagentCancel
from app.constants.cache import (
    RUNNING_SUBAGENT_THREAD_PREFIX,
    RUNNING_SUBAGENTS_PREFIX,
    RUNNING_SUBAGENTS_TTL,
    UNFINISHED_SUBAGENTS_PREFIX,
    UNFINISHED_SUBAGENTS_TTL,
)
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.models.agent_models import RunningSubagent, UnfinishedSubagent
from shared.py.wide_events import log


class RunningSubagents:
    """Currently-running subagents for one conversation, addressable by id."""

    def __init__(self, conversation_id: str) -> None:
        self._key = f"{RUNNING_SUBAGENTS_PREFIX}{conversation_id}"

    async def claim(self, subagent: RunningSubagent) -> bool:
        """Mark a subagent live; False when another run already holds its thread.

        Without Redis there is nothing to coordinate on, so the run is allowed —
        the same degradation the executor busy lock applies.
        """
        client = redis_cache.client
        if not client:
            return True
        thread_key = f"{RUNNING_SUBAGENT_THREAD_PREFIX}{subagent.subagent_thread_id}"
        if not await client.set(
            thread_key, subagent.subagent_id, nx=True, ex=RUNNING_SUBAGENTS_TTL
        ):
            return False
        # Equivalent under mutation: every reader json.loads the record, so key order is invisible.
        record = json.dumps(asdict(subagent), sort_keys=True)  # pragma: no mutate
        await client.hset(self._key, mapping={subagent.subagent_id: record})
        await client.expire(self._key, RUNNING_SUBAGENTS_TTL)
        return True

    async def deregister(self, subagent: RunningSubagent) -> None:
        """Drop a subagent that finished or parked, freeing its thread."""
        client = redis_cache.client
        if client:
            await client.hdel(self._key, subagent.subagent_id)
            await client.delete(f"{RUNNING_SUBAGENT_THREAD_PREFIX}{subagent.subagent_thread_id}")

    async def live(self) -> list[RunningSubagent]:
        """Every currently-running subagent for this conversation."""
        if not redis_cache.client:
            return []
        raw = await redis_cache.client.hgetall(self._key)
        return [subagent for value in raw.values() if (subagent := _decode(value)) is not None]

    async def get(self, subagent_id: str) -> RunningSubagent | None:
        """Return the named subagent if it is still running, else None."""
        return next(
            (s for s in await self.live() if s.subagent_id == subagent_id),
            None,
        )

    async def stop_dispatched_by(self, stream_id: str) -> list[RunningSubagent]:
        """Stop every run the stream dispatched, and every run those dispatched in turn.

        A background run outlives the stream that dispatched it, so stopping that
        stream alone never reaches it.
        """
        live = await self.live()
        stopped: list[RunningSubagent] = []
        stopped_streams = {stream_id}
        parents = [stream_id]
        while parents:
            parent = parents.pop()
            for subagent in live:
                if subagent.dispatched_by != parent or subagent.stream_id in stopped_streams:
                    continue
                await _stop(subagent)
                stopped.append(subagent)
                if subagent.stream_id:
                    stopped_streams.add(subagent.stream_id)
                    parents.append(subagent.stream_id)
        return stopped

    async def stop_streams(self, stream_ids: Collection[str]) -> list[RunningSubagent]:
        """Stop the runs on these streams and every run they dispatched; return the ones this call stopped."""
        stopped: list[RunningSubagent] = []
        for subagent in await self.live():
            if subagent.stream_id in stream_ids and await _stop(subagent):
                stopped.append(subagent)
                stopped.extend(await self.stop_dispatched_by(subagent.stream_id))
        return stopped


class UnfinishedSubagents:
    """A conversation's subagents that ended unfinished, addressable by id until one is resumed."""

    def __init__(self, conversation_id: str) -> None:
        self._key = f"{UNFINISHED_SUBAGENTS_PREFIX}{conversation_id}"

    async def remember(self, subagent: UnfinishedSubagent) -> None:
        """Keep what rebuilds the subagent, so its delegator can continue it."""
        client = redis_cache.client
        await client.hset(self._key, mapping={subagent.subagent_id: subagent.model_dump_json()})
        await client.expire(self._key, UNFINISHED_SUBAGENTS_TTL)

    async def take(self, subagent_id: str) -> UnfinishedSubagent | None:
        """Remove and return the named subagent; None when there is no unfinished one by that id."""
        client = redis_cache.client
        raw = await client.hget(self._key, subagent_id)
        if raw is None or not await client.hdel(self._key, subagent_id):
            return None
        return UnfinishedSubagent.model_validate_json(raw)


async def stop_stream(conversation_id: str, stream_id: str) -> list[RunningSubagent]:
    """Stop a stream and every subagent it dispatched, however deep; the one way to stop a run."""
    await request_stop(stream_id)
    return await RunningSubagents(conversation_id).stop_dispatched_by(stream_id)


async def _stop(subagent: RunningSubagent) -> bool:
    """Stop the run's own stream, a shared one stopping with its dispatcher; False when already stopped."""
    if not subagent.stream_id:
        # Recorded before runs carried a stream (an older replica, mid-rollout): the
        # thread's cancel flag is the stop that replica still reads.
        await SubagentCancel(subagent.subagent_thread_id).request()
    elif await stop_requested(subagent.stream_id):
        return False
    else:
        await request_stop(subagent.stream_id)
        log.info(
            f"{LogTag.AGENT} Stopped a running subagent",
            subagent_id=subagent.subagent_id,
            stream_id=subagent.stream_id,
        )
    return True


def _decode(value: str) -> RunningSubagent | None:
    """Decode one stored record, skipping anything unreadable."""
    try:
        return RunningSubagent(**json.loads(value))
    except (json.JSONDecodeError, TypeError):
        log.warning(f"{LogTag.AGENT} Discarding unreadable running-subagent record")
        return None
