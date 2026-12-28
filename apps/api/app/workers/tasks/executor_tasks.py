"""Continue an executor run that paused at the end of its time slot, on its own thread and work."""

from collections.abc import Mapping

from app.agents.core.background.executor_queue import (
    get_lock_holder,
    parse_lock_value,
    prepare_run_from_item,
    release_lock_if_owned,
)
from app.agents.core.background.executor_runner import (
    end_paused_work,
    paused_work_open,
    queue_continuation,
    run_executor_background,
)
from app.agents.core.background.session import run_user_from_configurable, teardown_session
from app.constants.cache import EXECUTOR_CONTINUE_BACKOFF
from app.constants.log_tags import LogTag
from app.models.agent_config import ExecutorRunItem
from shared.py.wide_events import log


async def continue_executor_run(
    ctx: Mapping[str, object],  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    conversation_id: str,
    item: ExecutorRunItem,
    attempt: int = 0,
) -> str:
    """Resume the paused run from its checkpoint and drive it here, through to its next slot or its end.

    Work a Stop ended while it was paused is not continued. A conversation another run took
    is retried later; past the last retry the work ends failed.
    """
    task_id = item.get("task_id") or ""
    log.set(conversation_id=conversation_id, task_id=task_id, continuation_attempt=attempt)
    user_id = run_user_from_configurable(item.get("configurable") or {}).user_id
    prepared = await prepare_run_from_item(conversation_id, item)
    if prepared is not None:
        if not await paused_work_open(conversation_id, user_id, task_id):
            await release_lock_if_owned(conversation_id, prepared.run.stream_id, task_id)
            teardown_session(prepared.run.stream_id)
            return f"continuation_stopped:{task_id}"
        cut = await run_executor_background(prepared.run, prepared.task, prepared.configurable)
        return f"continued:{task_id} ({cut.value if cut else 'ended'})"
    holder = await get_lock_holder(conversation_id)
    if holder is not None and parse_lock_value(holder)[1] == task_id:
        # Queued twice, by the process that paused it and by the sweep: the other job has it.
        return f"continuation_running:{task_id}"
    if attempt + 1 < len(EXECUTOR_CONTINUE_BACKOFF):
        await queue_continuation(conversation_id, item, attempt + 1)
        return f"continuation_deferred:{task_id}"
    log.error(
        f"{LogTag.AGENT} Paused executor run could not be continued: its conversation stayed busy",
        conversation_id=conversation_id,
        task_id=task_id,
    )
    await end_paused_work(conversation_id, user_id, task_id, item.get("paused_stream_id"))
    return f"continuation_dropped:{task_id}"
