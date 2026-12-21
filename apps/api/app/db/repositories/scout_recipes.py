"""Repository for the scout_recipes table.

One learned watch per integration tool list, shared (user_id NULL) or one user's; the key
(integration_id, tool_fingerprint, user_id) is UNIQUE with NULLs colliding, so two shared recipes
for one tool list cannot coexist.
"""

from collections.abc import Sequence

from sqlalchemy import select

from app.db.repositories.errors import RepositoryError
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.briefings import ScoutRecipeRow
from app.db.unit_of_work import unit_of_work
from app.models.scout_models import ScoutRecipeDocument, ScoutRecipeUpdate

_KEY = (ScoutRecipeRow.integration_id, ScoutRecipeRow.tool_fingerprint, ScoutRecipeRow.user_id)


class ScoutRecipesRepository(PostgresRepository[ScoutRecipeDocument, ScoutRecipeUpdate]):
    table = ScoutRecipeRow
    document_model = ScoutRecipeDocument
    update_model = ScoutRecipeUpdate
    uses_object_id = True

    async def find_shared(
        self, integration_id: str, tool_fingerprint: str
    ) -> ScoutRecipeDocument | None:
        """Return the recipe any user of the integration's tool list may adopt, or None."""
        return await self._find_one(
            ScoutRecipeRow.integration_id == integration_id,
            ScoutRecipeRow.tool_fingerprint == tool_fingerprint,
            ScoutRecipeRow.user_id.is_(None),
        )

    async def lock_existing(self, recipe_ids: Sequence[str]) -> list[str]:
        """Lock the recipes that exist until the transaction ends; return their ids.

        A scout adopting a locked recipe waits, then fails its foreign key once the recipe is deleted.
        """
        statement = (
            select(ScoutRecipeRow.id).where(ScoutRecipeRow.id.in_(recipe_ids)).with_for_update()
        )
        return [str(recipe_id) for recipe_id in await self._scalars(statement)]

    @unit_of_work
    async def store(self, recipe: ScoutRecipeDocument) -> ScoutRecipeDocument:
        """Store recipe on its key, replacing the one learned before; return it with its id."""
        upsert = self._insert_statement(recipe)
        statement = upsert.on_conflict_do_update(
            index_elements=list(_KEY),
            set_={
                "watch": upsert.excluded.watch,
                "learned_at": upsert.excluded.learned_at,
            },
        ).returning(ScoutRecipeRow.id)
        recipe_id = str((await self._scalars(statement))[0])
        stored = await self.get(recipe_id)
        if stored is None:
            raise RepositoryError(f"scout recipe {recipe_id} vanished mid-store")
        return stored


scout_recipes_repository = ScoutRecipesRepository()
