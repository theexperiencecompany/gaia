"""App learner provisioning, queued by a learnable app connect."""

from app.models.integration_event_models import IntegrationConnectedPayload
from app.services.todos.app_learner import provision_app_learner
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def provision_app_learner_task(
    _ctx: ArqJobContext, user_id: str, connected: dict[str, object]
) -> str:
    """Make sure the user's app learner exists, watches and hears this connect; a failure raises so the job records it."""
    log.set(user_id=user_id)
    await provision_app_learner(user_id, IntegrationConnectedPayload.model_validate(connected))
    return f"provision_app_learner {user_id}"
