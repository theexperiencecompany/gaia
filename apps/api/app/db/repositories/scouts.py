"""Repository for the scouts table: one row per (user, connected integration), UNIQUE."""

from collections.abc import Sequence

from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.briefings import ScoutRow
from app.models.scout_models import ScoutDocument, ScoutUpdate

_KEY = (ScoutRow.user_id, ScoutRow.integration_id)


class ScoutsRepository(UserScopedPostgresRepository[ScoutDocument, ScoutUpdate]):
    """One scout per (user, connected integration), each naming the recipe it replays."""

    table = ScoutRow
    document_model = ScoutDocument
    update_model = ScoutUpdate
    uses_object_id = True

    async def find_for(self, user_id: str, integration_id: str) -> ScoutDocument | None:
        """Return the user's scout for the integration, or None."""
        return await self._find_one(
            self._owned_by(user_id), ScoutRow.integration_id == integration_id
        )

    async def replace(self, scout: ScoutDocument) -> None:
        """Store scout as the user's one scout for its integration, replacing any earlier one."""
        upsert = self._insert_statement(scout)
        replaced = {
            name: upsert.excluded[name]
            for name in (*ScoutDocument.model_fields, "updated_at")
            if name != "id"
        }
        await self._rowcount(upsert.on_conflict_do_update(index_elements=list(_KEY), set_=replaced))

    async def count_on_recipe(self, recipe_id: str) -> int:
        """Count the users whose scout replays the recipe, across every user."""
        return await self._count(ScoutRow.recipe_id == recipe_id)

    async def delete_on_recipes(self, recipe_ids: Sequence[str]) -> int:
        """Delete every user's scout that replays one of the recipes; return how many."""
        return await self._delete_where(ScoutRow.recipe_id.in_(recipe_ids))

    async def delete_for(self, user_id: str, integration_id: str) -> int:
        """Delete the user's scout for the integration; return how many went."""
        return await self._delete_where(
            self._owned_by(user_id), ScoutRow.integration_id == integration_id
        )


scouts_repository = ScoutsRepository()
