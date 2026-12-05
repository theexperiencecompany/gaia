"""Repository for the artifacts table: OpenUI artifact programs, owner-scoped.

No cache: an artifact is read when its card or viewer opens, rarely twice in a row.
"""

from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.content import ArtifactRow
from app.models.openui_artifact_models import OpenUIArtifact, OpenUIArtifactUpdate


class OpenUIArtifactsRepository(UserScopedPostgresRepository[OpenUIArtifact, OpenUIArtifactUpdate]):
    table = ArtifactRow
    document_model = OpenUIArtifact
    update_model = OpenUIArtifactUpdate
    uses_object_id = True

    async def ids_in_conversation(self, user_id: str, conversation_id: str) -> list[str]:
        """Return the ids of the artifacts one of the owner's conversations made."""
        return await self._distinct(
            "id", ArtifactRow.user_id == user_id, ArtifactRow.conversation_id == conversation_id
        )

    async def delete_for_conversation(self, user_id: str, conversation_id: str) -> int:
        """Delete every artifact one of the owner's conversations made."""
        return await self._delete_where(
            ArtifactRow.user_id == user_id, ArtifactRow.conversation_id == conversation_id
        )


openui_artifact_repository = OpenUIArtifactsRepository()
