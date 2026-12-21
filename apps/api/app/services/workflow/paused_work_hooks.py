"""Paused work follows its integration: any connect of it queues the resume of what its death paused.

Kept apart from integration_pause: the integration hook registry imports this, and the
pause module reaches the workflow service, which imports integration modules back.
"""

from app.constants.workflows import RESUME_PAUSED_WORK_TASK
from app.services.integrations.hooks import IntegrationConnection, IntegrationHooks
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job


async def queue_paused_work_resume(connection: IntegrationConnection) -> None:
    """Enqueue the resume of the workflows and todo watches the integration's death paused."""
    pool = await RedisPoolManager.get_pool()
    await enqueue_worker_job(
        pool,
        RESUME_PAUSED_WORK_TASK,
        connection.user_id,
        connection.integration_id,
        connection.account.id if connection.account is not None else None,
        connection.primary_live,
    )


PAUSED_WORK_HOOKS = IntegrationHooks(name="paused_work", on_connected=queue_paused_work_resume)
