"""The leaked-recipe purge removes exactly the named recipes and their adopters' scouts, once, on real Postgres."""

from datetime import UTC, datetime

import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.scout_recipes import scout_recipes_repository
from app.db.repositories.scouts import scouts_repository
from app.models.scout_models import ScoutDocument, ScoutRecipeDocument, ScoutStatus
from scripts import purge_leaked_scout_recipes as purge

ADOPTER = "6812f0b3c9a14e2b7d5a9311"
BYSTANDER = "6812f0b3c9a14e2b7d5a9312"
_AT = datetime(2026, 12, 4, tzinfo=UTC)


async def _recipe(integration_id: str, user_id: str | None = None) -> ScoutRecipeDocument:
    return await scout_recipes_repository.store(
        ScoutRecipeDocument(
            integration_id=integration_id, tool_fingerprint="fp", user_id=user_id, learned_at=_AT
        )
    )


async def _watching(user_id: str, recipe: ScoutRecipeDocument) -> None:
    await scouts_repository.replace(
        ScoutDocument(
            user_id=user_id,
            integration_id=recipe.integration_id,
            status=ScoutStatus.WATCHING,
            tool_fingerprint="fp",
            recipe_id=recipe.id,
            learned_at=_AT,
        )
    )


@pytest.fixture
async def leaked_and_kept(
    make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> tuple[ScoutRecipeDocument, ScoutRecipeDocument]:
    await make_user(ADOPTER)
    await make_user(BYSTANDER)
    leaked = await _recipe("linear")
    kept = await _recipe("github")
    await _watching(ADOPTER, leaked)
    await _watching(BYSTANDER, kept)
    assert leaked.id is not None
    monkeypatch.setattr(purge, "LEAKED_RECIPE_IDS", (leaked.id, "6812f0b3c9a14e2b7d5a9399"))
    return leaked, kept


async def test_a_dry_run_counts_and_deletes_nothing(leaked_and_kept) -> None:
    leaked, _ = leaked_and_kept

    assert await purge.purge_leaked_recipes(apply=False) == (1, 1)

    assert await scout_recipes_repository.get(leaked.id) is not None
    assert await scouts_repository.find_for(ADOPTER, "linear") is not None


async def test_apply_deletes_the_named_recipe_and_its_adopters_only_and_is_idempotent(
    leaked_and_kept,
) -> None:
    leaked, kept = leaked_and_kept

    assert await purge.purge_leaked_recipes(apply=True) == (1, 1)
    assert await purge.purge_leaked_recipes(apply=True) == (0, 0)

    assert await scout_recipes_repository.get(leaked.id) is None
    assert await scouts_repository.find_for(ADOPTER, "linear") is None
    assert await scout_recipes_repository.get(kept.id) is not None
    assert await scouts_repository.find_for(BYSTANDER, "github") is not None
