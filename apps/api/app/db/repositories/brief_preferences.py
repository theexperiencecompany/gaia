"""Repository for the brief_app_preferences table: the rules a user set for reading their apps."""

from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.briefings import BriefAppPreferenceRow
from app.models.brief_preference_models import (
    BriefAppPreferenceDocument,
    BriefAppPreferenceUpdate,
)


class BriefPreferencesRepository(
    UserScopedPostgresRepository[BriefAppPreferenceDocument, BriefAppPreferenceUpdate]
):
    """The rules a user set for how the brief reads each of their apps."""

    table = BriefAppPreferenceRow
    document_model = BriefAppPreferenceDocument
    update_model = BriefAppPreferenceUpdate
    uses_object_id = True

    async def remove(self, user_id: str, preference_id: str) -> bool:
        """Remove one of the user's rules; False when they hold none by that id."""
        return (
            await self._delete_where(
                self._owned_by(user_id), BriefAppPreferenceRow.id == preference_id
            )
            > 0
        )


brief_preferences_repository = BriefPreferencesRepository()
