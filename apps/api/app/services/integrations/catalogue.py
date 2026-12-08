"""The integration catalogue a pod serves, and the integrations row every id in it needs."""

from app.config.oauth_config import known_integrations
from app.db.repositories.integrations import integration_repository
from app.services.composio.instance_toolkits import load_instance_toolkits
from app.services.composio.user_toolkits import load_user_toolkits


async def load_integration_catalogue() -> None:
    """Load the instance toolkits, then the user toolkits that may not shadow them, then register every id.

    A pod registers each id it can resolve before it serves, so a user record naming one never misses its row.
    """
    await load_instance_toolkits()
    await load_user_toolkits()
    await integration_repository.register_platform(known_integrations())
