"""The app learner follows connects: an app account newly connecting queues the learner's provisioning.

Kept apart from app_learner: the integration hook registry imports this, and provisioning
reaches the task service, which imports the registry back.
"""

from app.constants.task_work import PROVISION_APP_LEARNER_TASK
from app.services.integrations.hooks import IntegrationConnection, IntegrationHooks
from app.services.integrations.integration_events import integration_connected_payload
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job


async def queue_app_learner_provision(connection: IntegrationConnection) -> None:
    """Queue the learner's provisioning, carrying the connect it learns from, when an app account newly connects."""
    if not connection.newly_connected:
        return
    payload = await integration_connected_payload(connection)
    pool = await RedisPoolManager.get_pool()
    await enqueue_worker_job(
        pool, PROVISION_APP_LEARNER_TASK, connection.user_id, payload.model_dump()
    )


APP_LEARNER_HOOKS = IntegrationHooks(name="app_learner", on_connected=queue_app_learner_provision)
