"""A scout follows its integration: learned in the background on connect, dropped once it stays disconnected.

A disconnect only queues the forget, SCOUT_FORGET_GRACE out: reconnecting the same app (a new
sign-in, a re-auth) keeps its scout and everything the brief remembered from it, so what the
brief already showed never comes back as news. Kept apart from the scout service: the
integration hook registry imports this, and the service reaches the agent stack and
integration modules that import the registry back.
"""

from app.constants.scouts import FORGET_SCOUT_TASK, LEARN_SCOUT_TASK, SCOUT_FORGET_GRACE
from app.db.repositories.scouts import scouts_repository
from app.db.repositories.signal_memory import signal_memory_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.unit_of_work import unit_of_work
from app.services.integrations.hooks import IntegrationConnection, IntegrationHooks
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job


async def queue_scout_learn(connection: IntegrationConnection) -> None:
    """Enqueue a learn so the next brief already scouts a newly connected integration.

    An MCP client opening a server that never went away is no connect: a brief opens one per
    app, and learning each again took every database connection while the brief was gathered.
    """
    if not connection.newly_connected:
        return
    pool = await RedisPoolManager.get_pool()
    user_id, integration_id = connection.user_id, connection.integration_id
    await enqueue_worker_job(
        pool,
        LEARN_SCOUT_TASK,
        user_id,
        integration_id,
        _job_id=f"{LEARN_SCOUT_TASK}:{user_id}:{integration_id}",
    )


async def queue_scout_forget(user_id: str, integration_id: str) -> None:
    """Enqueue the disconnected integration's forget for when its reconnect grace is over."""
    pool = await RedisPoolManager.get_pool()
    await enqueue_worker_job(
        pool,
        FORGET_SCOUT_TASK,
        user_id,
        integration_id,
        _job_id=f"{FORGET_SCOUT_TASK}:{user_id}:{integration_id}",
        _defer_by=SCOUT_FORGET_GRACE,
    )


@unit_of_work
async def forget_integration(user_id: str, integration_id: str) -> bool:
    """Drop the integration's scout and signal memory unless it is connected again; say whether it was."""
    if await user_integration_repository.is_connected(user_id, integration_id):
        return False
    await scouts_repository.delete_for(user_id, integration_id)
    await signal_memory_repository.delete_for_integration(user_id, integration_id)
    return True


SCOUT_INTEGRATION_HOOKS = IntegrationHooks(
    name="briefing_scouts",
    on_connected=queue_scout_learn,
    on_disconnected=queue_scout_forget,
)
