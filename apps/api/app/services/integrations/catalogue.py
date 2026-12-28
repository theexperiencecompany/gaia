"""The integration catalogue a pod serves."""

from app.config.settings import settings
from app.services.composio.instance_toolkits import load_instance_toolkits
from app.services.composio.user_toolkits import load_user_toolkits
from app.services.integrations.catalogue_sync import sync_catalogue


async def load_integration_catalogue() -> None:
    """Load the instance toolkits, then the user toolkits that may not shadow them.

    The release step has written every app's row by now; a development database, which has no
    release step, is brought up to date here, as its schema is.
    """
    await load_instance_toolkits()
    await load_user_toolkits()
    if settings.deployment.migrates_on_boot:
        await sync_catalogue()
