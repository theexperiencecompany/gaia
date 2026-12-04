"""Continue an executor run that paused at the end of its time slot, on its own thread and work."""

from collections.abc import Mapping

from app.agents.core.background.executor_queue import prepare_run_from_item
from app.agents.core.background.executor_runner import queue_continuation, run_executor_background
from app.agents.core.background.session import run_user_from_configurable
from app.constants.cache import EXECUTOR_CONTINUE_BACKOFF
from app.constants.conversation import WORK_NOT_CONTINUED_REPORT
from app.constants.log_tags import LogTag
from app.models.agent_config import ExecutorRunItem
from app.models.conversation_log_models import WorkOutcome
from app.services.conversation.work_log import WorkReport, record_work_finished
from shared.py.wide_events import log


async def continue_executor_run(
    ctx: Mapping[str, object],  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    conversation_id: str,
    item: ExecutorRunItem,
    attempt: int = 0,
) -> str:
    """Resume the paused run from its checkpoint and drive it here, through to its next slot or its end.

    A conversation another run holds is retried later; past the last retry the work ends failed.
    """
    task_id = item.get("task_id") or ""
    log.set(conversation_id=conversation_id, task_id=task_id, continuation_attempt=attempt)
    prepared = await prepare_run_from_item(conversation_id, item)
    if prepared is not None:
        cut = await run_executor_background(prepared.run, prepared.task, prepared.configurable)
        return f"continued:{task_id} ({cut.value if cut else 'ended'})"
    if attempt + 1 < len(EXECUTOR_CONTINUE_BACKOFF):
        await queue_continuation(conversation_id, item, attempt + 1)
        return f"continuation_deferred:{task_id}"
    log.error(
        f"{LogTag.AGENT} Paused executor run could not be continued: its conversation stayed busy",
        conversation_id=conversation_id,
        task_id=task_id,
    )
    await record_work_finished(
        conversation_id,
        run_user_from_configurable(item.get("configurable") or {}).user_id,
        task_id,
        WorkOutcome.FAILED,
        WorkReport(WORK_NOT_CONTINUED_REPORT),
    )
    return f"continuation_dropped:{task_id}"
