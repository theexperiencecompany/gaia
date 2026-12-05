"""A running run's stop mark, keyed by its stream id.

Written by work_cancel when a logged CancelWork (or the cancel_executor tool) names
the run, and by RunningSubagents when the run that dispatched a subagent stops. The
run reads it before each step and stops itself, in whichever process it runs. The
mark says who stopped the run when that is known, so its report blames no one wrongly.
"""

from app.constants.cache import RUN_STOP_PREFIX, RUN_STOP_TTL
from app.db.redis import redis_cache
from app.models.conversation_log_models import StopBy

#: The mark of a stop whose asker is not known: a cascade, or GAIA's own housekeeping.
_STOPPED = "1"


async def request_stop(stream_id: str, by: StopBy | None = None) -> None:
    """Mark the run on this stream stopped, by whoever asked when that is known."""
    mark = by.value if by is not None else _STOPPED
    await redis_cache.client.set(f"{RUN_STOP_PREFIX}{stream_id}", mark, ex=RUN_STOP_TTL)


async def stopped_by_user(stream_id: str) -> bool:
    """Whether the user's own Stop is what stopped the run on this stream."""
    return await redis_cache.client.get(f"{RUN_STOP_PREFIX}{stream_id}") == StopBy.USER.value


async def stop_requested(stream_id: str) -> bool:
    """Whether the run on this stream has been told to stop."""
    return bool(await redis_cache.client.exists(f"{RUN_STOP_PREFIX}{stream_id}"))
