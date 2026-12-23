"""Fire integration_connected, the event a task listens for to act when an app account signs in."""

from app.constants.tasks import HEAR_APP_EVENT
from app.constants.triggers import INTEGRATION_CONNECTED_TRIGGER
from app.models.app_event_models import AppEvent
from app.models.integration_event_models import IntegrationConnectedPayload
from app.services.integrations.hooks import IntegrationConnection, IntegrationHooks
from app.services.integrations.integration_resolver import IntegrationResolver
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.ids import new_object_id


async def integration_connected_payload(
    connection: IntegrationConnection,
) -> IntegrationConnectedPayload:
    """Describe a connect as the integration_connected event a watching task receives."""
    resolved = await IntegrationResolver.resolve(connection.integration_id)
    if resolved is None:
        raise LookupError(f"connected integration {connection.integration_id} resolves to nothing")
    account = connection.account
    return IntegrationConnectedPayload(
        integration_id=connection.integration_id,
        integration_name=resolved.name,
        gaia_account_id=account.id if account else None,
        gaia_account=account.display_name if account else None,
        account_label=account.label if account else None,
        reconnected=connection.reconnected,
    )


async def emit_integration_connected(connection: IntegrationConnection) -> None:
    """Queue integration_connected for the tasks listening for it; a re-auth of a live connection fires nothing."""
    if not connection.newly_connected:
        return
    payload = await integration_connected_payload(connection)
    pool = await RedisPoolManager.get_pool()
    await enqueue_worker_job(
        pool,
        HEAR_APP_EVENT,
        AppEvent(
            trigger_name=INTEGRATION_CONNECTED_TRIGGER,
            payload=payload.model_dump(),
            # Each connect is news of its own, even of an account that connected before.
            key=new_object_id(),
            user_id=connection.user_id,
        ),
    )


INTEGRATION_EVENT_HOOKS = IntegrationHooks(
    name="integration_events", on_connected=emit_integration_connected
)
