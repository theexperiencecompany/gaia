"""Daily reconciliation of stored integration statuses against providers."""

from app.services.integrations.integration_verifier import reconcile_stale_integrations
from app.workers.task_envelope import ArqJobContext


async def reconcile_integrations(_ctx: ArqJobContext) -> str:
    """Verify rows never verified or stale, healing lost OAuth callbacks."""
    verified = await reconcile_stale_integrations()
    return f"verified {verified} integration rows"
