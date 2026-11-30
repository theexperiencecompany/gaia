"""Repository for the scout_recipes collection: one learned watch per integration tool list, shared or one user's."""

from pymongo import ReturnDocument

from app.db.repositories.base import MongoRepository
from app.models.scout_models import ScoutRecipeDocument, ScoutRecipeUpdate


class ScoutRecipesRepository(MongoRepository[ScoutRecipeDocument, ScoutRecipeUpdate]):
    collection_name = "scout_recipes"
    document_model = ScoutRecipeDocument
    update_model = ScoutRecipeUpdate
    uses_object_id = True
    cache_policy = None

    async def find_shared(
        self, integration_id: str, tool_fingerprint: str
    ) -> ScoutRecipeDocument | None:
        """Return the recipe any user of the integration's tool list may adopt, or None."""
        return await self._find_one(
            {
                "integration_id": integration_id,
                "tool_fingerprint": tool_fingerprint,
                "user_id": None,
            }
        )

    async def store(self, recipe: ScoutRecipeDocument) -> ScoutRecipeDocument:
        """Store recipe on its key, replacing the one learned before with no failures; return it with its id."""
        key = {
            "integration_id": recipe.integration_id,
            "tool_fingerprint": recipe.tool_fingerprint,
            "user_id": recipe.user_id,
        }
        raw = await self._raw_collection().find_one_and_update(
            key,
            {"$set": recipe.model_dump(exclude={"id"})},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return self._to_model(raw)

    async def add_failed_user(self, recipe_id: str, user_id: str) -> ScoutRecipeDocument | None:
        """Count user_id among the users whose replay failed the recipe; return it as it now stands."""
        raw = await self._raw_collection().find_one_and_update(
            self._identity_filter(recipe_id),
            {"$addToSet": {"failed_user_ids": user_id}},
            return_document=ReturnDocument.AFTER,
        )
        return None if raw is None else self._to_model(raw)


scout_recipes_repository = ScoutRecipesRepository()
