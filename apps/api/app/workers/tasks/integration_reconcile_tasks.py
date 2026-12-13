"""Daily reconciliation of stored integration statuses against providers."""

from typing import Any

from app.services.integrations.integration_verifier import reconcile_stale_integrations


async def reconcile_integrations(ctx: dict[str, Any]) -> str:  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    """Verify rows never verified or stale, healing lost OAuth callbacks."""
    verified = await reconcile_stale_integrations()
    return f"verified {verified} integration rows"
