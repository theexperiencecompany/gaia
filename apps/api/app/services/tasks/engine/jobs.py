"""The worker jobs a run is handed over as, and its playbook is written in."""

from app.constants.tasks import (
    EXECUTE_TASK_RUN,
    LEARN_PLAYBOOK,
    LEARN_PLAYBOOK_JOB_ID,
    TASK_RUN_JOB_ID,
)
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job


async def enqueue_run(run_id: str, queue: str | None = None) -> None:
    """Queue a run for a worker, on the shared queue unless its task has its own; queueing it again while it waits or runs adds nothing."""
    await enqueue_worker_job(
        await RedisPoolManager.get_pool(),
        EXECUTE_TASK_RUN,
        run_id,
        _job_id=TASK_RUN_JOB_ID.format(run_id=run_id),
        _queue_name=queue,
    )


async def enqueue_learning(run_id: str) -> None:
    """Queue a look at whether a task's runs, this one the newest, are worth a playbook."""
    await enqueue_worker_job(
        await RedisPoolManager.get_pool(),
        LEARN_PLAYBOOK,
        run_id,
        _job_id=LEARN_PLAYBOOK_JOB_ID.format(run_id=run_id),
    )
