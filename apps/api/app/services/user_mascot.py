"""The user's own GAIA: read it, or store its name and look and report the change."""

from app.db.repositories.user_mascots import user_mascot_repository
from app.models.mascot_models import Mascot
from app.services.analytics_service import capture
from shared.py.analytics import UserId
from shared.py.analytics.catalog.settings import SettingsMascotUpdated


async def get_mascot(user_id: str) -> Mascot | None:
    """Return the user's GAIA, or None when they have not met it yet."""
    stored = await user_mascot_repository.get(user_id)
    return None if stored is None else Mascot(**stored.model_dump(include=set(Mascot.model_fields)))


async def set_mascot(user_id: str, mascot: Mascot) -> Mascot:
    """Store the user's GAIA whole and report what changed, never its name."""
    before = await user_mascot_repository.get(user_id)
    await user_mascot_repository.save(user_id, mascot)
    capture(
        UserId(user_id),
        SettingsMascotUpdated(
            is_first=before is None,
            is_renamed=before is None or before.name != mascot.name,
            skin=mascot.skin.value,
            accessory_count=mascot.accessory_count,
            eye_style=mascot.eye_style.value,
            has_eye_colour=mascot.eye_colour is not None,
        ),
    )
    return mascot
