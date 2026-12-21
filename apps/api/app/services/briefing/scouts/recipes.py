"""Scout recipes: one learned watch per integration tool list, adopted by every user who connects it.

A learn stores its watch as a recipe, shared when its steps are shape-only (scouts.shared), else
that user's alone; the learner's scout only names it. A user with no scout whose integration has
a shared recipe adopts it with no model call. A relearn after a recipe stopped reading a user's
app is stored as that user's own, so one account's trouble never rewrites what others replay.
"""

from datetime import datetime

from app.db.repositories.scout_recipes import scout_recipes_repository
from app.db.repositories.scouts import scouts_repository
from app.db.unit_of_work import unit_of_work
from app.models.scout_models import (
    ScoutDocument,
    ScoutRecipeDocument,
    ScoutStatus,
    ScoutWatch,
)


@unit_of_work
async def store_learned(user_id: str, recipe: ScoutRecipeDocument) -> ScoutDocument:
    """Store a learn's recipe and give the learner a scout naming it; return that scout."""
    stored = await scout_recipes_repository.store(recipe)
    return await adopt(user_id, stored, recipe.learned_at)


async def adopt(user_id: str, recipe: ScoutRecipeDocument, now: datetime) -> ScoutDocument:
    """Give the user a scout on the recipe, with a clean record; return it."""
    if recipe.id is None:
        raise ValueError(f"a {recipe.integration_id} recipe was read back without its id")
    scout = ScoutDocument(
        user_id=user_id,
        integration_id=recipe.integration_id,
        status=ScoutStatus.WATCHING if recipe.watch is not None else ScoutStatus.UTILITY,
        tool_fingerprint=recipe.tool_fingerprint,
        recipe_id=recipe.id,
        learned_at=now,
    )
    await scouts_repository.replace(scout)
    return scout


async def watch_of(scout: ScoutDocument) -> ScoutWatch:
    """Return the watch of the recipe a watching scout replays."""
    if scout.recipe_id is None:
        raise ValueError(f"a watching {scout.integration_id} scout names no recipe to replay")
    recipe = await scout_recipes_repository.get(scout.recipe_id)
    if recipe is None or recipe.watch is None:
        raise LookupError(f"scout recipe {scout.recipe_id} holds no watch to replay")
    return recipe.watch
