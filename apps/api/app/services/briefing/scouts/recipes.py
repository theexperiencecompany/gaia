"""Scout recipes: one learned watch per integration tool list, adopted by every user who connects it.

A learn stores its watch as a recipe, shared when its calls carry nothing of the learner's own
data (scouts.shared), else that user's alone; the learner's scout then only names it. A user
with no scout whose integration has a shared recipe adopts it with no model call. A replay one
user's app fails counts against that user's scout; the recipe is relearned once as many of its
users as SCOUT_REPLAY_FAILURES_BEFORE_RELEARN (or all of them, when fewer) have failed it, and a
relearn replaces it in place, so every adopter replays the new calls.
"""

from datetime import datetime

from app.constants.scouts import SCOUT_REPLAY_FAILURES_BEFORE_RELEARN
from app.db.repositories.scout_recipes import scout_recipes_repository
from app.db.repositories.scouts import scouts_repository
from app.models.scout_models import (
    ScoutDocument,
    ScoutRecipeDocument,
    ScoutStatus,
    ScoutWatch,
)


async def store_learned(scout: ScoutDocument, *, shared: bool) -> ScoutDocument:
    """Store a learn's watch as its recipe and the learner's scout as naming it; return that scout."""
    recipe = await scout_recipes_repository.store(
        ScoutRecipeDocument(
            integration_id=scout.integration_id,
            tool_fingerprint=scout.tool_fingerprint,
            user_id=None if shared else scout.user_id,
            watch=scout.own_watch,
            learned_at=scout.learned_at,
        )
    )
    return await adopt(scout.user_id, recipe, scout.learned_at)


async def adopt(user_id: str, recipe: ScoutRecipeDocument, now: datetime) -> ScoutDocument:
    """Give the user a scout on the recipe, with a clean record; return it."""
    if recipe.id is None:
        raise ValueError(f"a {recipe.integration_id} recipe was read back without its id")
    scout = ScoutDocument(
        user_id=user_id,
        integration_id=recipe.integration_id,
        status=ScoutStatus.WATCHING if recipe.watch is not None else ScoutStatus.NOTHING_TO_WATCH,
        tool_fingerprint=recipe.tool_fingerprint,
        recipe_id=recipe.id,
        learned_at=now,
    )
    await scouts_repository.replace(scout)
    return scout


async def watch_of(scout: ScoutDocument) -> ScoutWatch:
    """Return the watch a watching scout replays: its recipe's, or its own when stored before recipes."""
    if scout.recipe_id is None:
        own = scout.own_watch
        if own is None:
            raise ValueError("a watching scout without a recipe always holds its own watch")
        return own
    recipe = await scout_recipes_repository.get(scout.recipe_id)
    if recipe is None or recipe.watch is None:
        raise LookupError(f"scout recipe {scout.recipe_id} holds no watch to replay")
    return recipe.watch


async def recipe_failed(scout: ScoutDocument) -> bool:
    """Count the user against their scout's recipe; whether enough of its users failed it to relearn.

    A scout stored before recipes is its user's alone, so its own failure is enough.
    """
    if scout.recipe_id is None:
        return True
    recipe = await scout_recipes_repository.add_failed_user(scout.recipe_id, scout.user_id)
    if recipe is None:
        raise LookupError(f"scout recipe {scout.recipe_id} vanished while a replay failed it")
    users = await scouts_repository.count_on_recipe(scout.recipe_id)
    return len(recipe.failed_user_ids) >= min(SCOUT_REPLAY_FAILURES_BEFORE_RELEARN, users)
