"""Compute which integrations a task requires and which are missing."""

from collections.abc import Sequence

from app.config.oauth_config import get_integration_by_id
from app.services.integrations.integration_status import get_all_integrations_status


async def confirm_disconnected(user_id: str, integration_ids: Sequence[str]) -> list[str]:
    """Return the subset of integration_ids the user genuinely has not connected.

    Unlike the rest of this module, these ids come from a run's own claim, not
    declared steps — a model can misname an integration or blame a connected
    one, so this checks against real status before trusting it. Unknown ids
    are dropped rather than reported missing.
    """
    if not integration_ids:
        return []

    status_map = await get_all_integrations_status(user_id)
    return [
        integration_id
        for integration_id in dict.fromkeys(integration_ids)
        if get_integration_by_id(integration_id) is not None and not status_map.get(integration_id)
    ]
