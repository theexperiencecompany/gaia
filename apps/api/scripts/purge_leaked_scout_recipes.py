#!/usr/bin/env python3
"""Delete the two shared scout recipes that held one customer's ids, so they relearn shape-only.

On 2026-11-26 (Slack) and 2026-12-04 (a customer's own integration) a learn froze a recipe with
literal DM channel and conversation ids and stored it as every user's. Every other adopter's
replay failed on it. The sharing rule now refuses such a recipe (app/services/briefing/scouts/
shared.py); these two rows predate it. Each recipe's adopters lose their scout row too, since a
scout with no recipe cannot replay: their next brief adopts or learns afresh. Idempotent: ids
already gone are skipped.

Dry run unless --apply. Run it once on prod after the release that carries the sharing rule:

    cd apps/api && uv run python -m scripts.purge_leaked_scout_recipes
    cd apps/api && uv run python -m scripts.purge_leaked_scout_recipes --apply
"""

import asyncio
from typing import Final

from app.db.postgresql import run_with_postgres
from app.db.repositories.scout_recipes import scout_recipes_repository
from app.db.repositories.scouts import scouts_repository
from app.db.unit_of_work import unit_of_work
from scripts._cli import apply_requested

#: Slack (shared, learned 2026-11-26) and integration 76d841c3-84e1-4f35-a118-830e48365681 (learned 2026-12-04).
LEAKED_RECIPE_IDS: Final[tuple[str, ...]] = ("6b0da433e44dab570bce7e13", "6b1247d2e44dab570bdcb112")


@unit_of_work
async def purge_leaked_recipes(*, apply: bool) -> tuple[int, int]:
    """Return (recipes, adopter scouts) found, and deleted when apply."""
    recipes = await scout_recipes_repository.lock_existing(LEAKED_RECIPE_IDS)
    scouts = sum([await scouts_repository.count_on_recipe(recipe_id) for recipe_id in recipes])
    if apply and recipes:
        await scouts_repository.delete_on_recipes(recipes)
        for recipe_id in recipes:
            await scout_recipes_repository.delete(recipe_id)
    return len(recipes), scouts


async def main() -> None:
    """Run the purge as a dry run, or for real with --apply, and print what it found or deleted."""
    apply = apply_requested(__doc__)
    recipes, scouts = await purge_leaked_recipes(apply=apply)
    if not apply:
        print(
            f"DRY RUN: {recipes} of {len(LEAKED_RECIPE_IDS)} leaked recipes stored, {scouts} adopter scouts"
        )
        print("Re-run with --apply to delete them and their adopters' scouts.")
        return
    print(f"deleted {recipes} recipes and {scouts} adopter scouts")


if __name__ == "__main__":
    asyncio.run(run_with_postgres(main()))
