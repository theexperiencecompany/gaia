"""The worker job each run is handed over as."""

from app.constants.tasks import EXECUTE_TASK_RUN, TASK_RUN_JOB_ID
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
