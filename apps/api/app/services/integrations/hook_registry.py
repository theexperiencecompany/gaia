"""Every feature that follows a user's integrations, and the emitters the connect and disconnect paths call."""

from app.constants.log_tags import LogTag
from app.services.briefing.scouts.lifecycle import SCOUT_INTEGRATION_HOOKS
from app.services.integrations.hooks import IntegrationConnection, IntegrationHooks
from app.services.integrations.integration_events import INTEGRATION_EVENT_HOOKS
from app.services.tasks.app_learner_hooks import APP_LEARNER_HOOKS
from app.services.workflow.paused_work_hooks import PAUSED_WORK_HOOKS
from shared.py.wide_events import log

INTEGRATION_HOOKS: tuple[IntegrationHooks, ...] = (
    APP_LEARNER_HOOKS,
    INTEGRATION_EVENT_HOOKS,
    SCOUT_INTEGRATION_HOOKS,
    PAUSED_WORK_HOOKS,
)


async def emit_connected(connection: IntegrationConnection) -> None:
    """Run every connect hook; one that fails is logged and never fails the connect."""
    for hooks in INTEGRATION_HOOKS:
        try:
            await hooks.on_connected(connection)
        except Exception as e:
            log.warning(
                f"{LogTag.INTEGRATION} An integration connect hook failed",
                hook=hooks.name,
                integration_id=connection.integration_id,
                error=str(e),
                error_type=type(e).__name__,
            )


async def emit_disconnected(user_id: str, integration_id: str) -> None:
    """Run every disconnect hook; a failure propagates, so the disconnect fails with it."""
    for hooks in INTEGRATION_HOOKS:
        if hooks.on_disconnected is not None:
            await hooks.on_disconnected(user_id, integration_id)
