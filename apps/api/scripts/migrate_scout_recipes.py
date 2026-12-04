"""Expand migration: move every scout stored with its own watch onto a scout_recipes entry.

A scout holding its own playbook, sources and criteria, and naming no recipe, gets one: shared
by every user of its integration's tool list when its calls carry nothing of the learner's own
data (scouts.shared.is_shared_stored), else that user's alone. A key that already has a recipe
is adopted as it stands, never overwritten; the newest learn wins a key. The scout keeps its
own watch: the previous release serves while the release step runs and replays it. contract()
drops it a release later. A scout already naming a recipe is left alone, so re-running is safe.

    cd apps/api && uv run python -m scripts.migrate_scout_recipes [--apply]
"""

import asyncio
from collections.abc import Mapping

from pymongo import DESCENDING, ReturnDocument

from app.db.mongodb.collections import get_async_collection
from app.db.postgresql import run_with_postgres
from app.db.repositories.users import user_repository
from app.models.scout_models import ScoutRecipeDocument, ScoutStatus, ScoutWatch
from app.services.briefing.scouts.shared import is_shared_stored
from app.services.workflow.playbook.evaluator import PlaybookUser
from app.utils.timezone import Timezone
from scripts._cli import apply_requested

_OWN_WATCH = ("playbook", "sources", "criteria")
_UNADOPTED = {
    "recipe_id": None,
    "status": {"$in": [ScoutStatus.WATCHING.value, ScoutStatus.NOTHING_TO_WATCH.value]},
}
_READ = ("user_id", "integration_id", "status", "tool_fingerprint", "learned_at", *_OWN_WATCH)

scouts_collection = get_async_collection("scouts")
recipes_collection = get_async_collection("scout_recipes")


async def _learners(user_ids: set[str]) -> dict[str, PlaybookUser]:
    """Return the identity each learner's calls are checked against, for every user still here."""
    return {
        user.id: PlaybookUser(
            email=user.email or "", name=user.name or "", timezone=Timezone.utc().value
        )
        for user in await user_repository.find_by_ids(user_ids)
    }


def _recipe(row: Mapping[str, object], learner: PlaybookUser | None) -> ScoutRecipeDocument:
    """Return the recipe a stored scout's own watch becomes; a scout whose learner is gone is never shared."""
    watching = row["status"] == ScoutStatus.WATCHING.value
    watch = (
        ScoutWatch.model_validate({f: row[f] for f in _OWN_WATCH if f in row}) if watching else None
    )
    shared = watch is None or (
        learner is not None and is_shared_stored(watch.playbook.steps, learner)
    )
    return ScoutRecipeDocument.model_validate(
        {
            "integration_id": row["integration_id"],
            "tool_fingerprint": row["tool_fingerprint"],
            "user_id": None if shared else row["user_id"],
            "watch": watch,
            "learned_at": row["learned_at"],
        }
    )


async def _adopt(row: Mapping[str, object], recipe: ScoutRecipeDocument) -> None:
    """Store the recipe unless its key holds one already, and name whichever stands on the scout."""
    key = {
        "integration_id": recipe.integration_id,
        "tool_fingerprint": recipe.tool_fingerprint,
        "user_id": recipe.user_id,
    }
    stored = await recipes_collection.find_one_and_update(
        key,
        {"$setOnInsert": recipe.model_dump(exclude={"id", *key})},
        upsert=True,
        projection={"_id": 1},
        return_document=ReturnDocument.AFTER,
    )
    await scouts_collection.update_one(
        {"_id": row["_id"], "recipe_id": None}, {"$set": {"recipe_id": str(stored["_id"])}}
    )


async def migrate(apply: bool) -> int:
    """Put every scout still holding its own watch on a recipe; return how many."""
    rows = [
        row
        async for row in scouts_collection.find(_UNADOPTED, dict.fromkeys(_READ, 1)).sort(
            "learned_at", DESCENDING
        )
    ]
    learners = await _learners({str(row["user_id"]) for row in rows})
    recipes = [(row, _recipe(row, learners.get(str(row["user_id"])))) for row in rows]
    if apply:
        for row, recipe in recipes:
            await _adopt(row, recipe)
    shared = sum(1 for _, recipe in recipes if recipe.user_id is None)
    mode = "APPLY" if apply else "DRY RUN"
    print(f"[{mode}] scouts onto recipes shared={shared} own={len(recipes) - shared}")
    return len(recipes)


async def contract(apply: bool) -> int:
    """Adopt what the previous release learned since, then drop every scout's own watch."""
    await migrate(apply)
    legacy = {
        "$and": [
            {"$or": [{field: {"$exists": True}} for field in _OWN_WATCH]},
            {"$or": [{"recipe_id": {"$ne": None}}, {"status": ScoutStatus.LEARN_FAILED.value}]},
        ]
    }
    dropped = await scouts_collection.count_documents(legacy)
    if apply:
        await scouts_collection.update_many(legacy, {"$unset": dict.fromkeys(_OWN_WATCH, "")})
    print(f"[{'APPLY' if apply else 'DRY RUN'}] dropped the own watch from {dropped} scouts")
    return dropped


if __name__ == "__main__":
    asyncio.run(run_with_postgres(migrate(apply=apply_requested(__doc__))))
