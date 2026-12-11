"""ScoutsRepository and ScoutRecipesRepository on real Postgres: one scout per integration, one recipe per key."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.repositories.scout_recipes import ScoutRecipesRepository
from app.db.repositories.scouts import ScoutsRepository
from app.models.playbook_models import PlaybookBody, ToolStep
from app.models.scout_models import (
    ScoutCriteria,
    ScoutDocument,
    ScoutRecipeDocument,
    ScoutStatus,
    ScoutWatch,
)
from shared.py.ids import new_object_id

_START = datetime(2026, 10, 20, 7, 0, tzinfo=UTC)
_DAY = timedelta(days=1)
OWNER = "6812f0b3c9a14e2b7d5a9301"
SOMEONE_ELSE = "6812f0b3c9a14e2b7d5a9302"
U1 = "6812f0b3c9a14e2b7d5a9303"
U2 = "6812f0b3c9a14e2b7d5a9304"
U3 = "6812f0b3c9a14e2b7d5a9305"


@pytest.fixture
async def scouts(make_user: MakeUser) -> ScoutsRepository:
    for user_id in (OWNER, SOMEONE_ELSE, U1, U2, U3):
        await make_user(user_id)
    return ScoutsRepository()


@pytest.fixture
def recipes(scouts: ScoutsRepository) -> ScoutRecipesRepository:
    return ScoutRecipesRepository()


def _scout(fingerprint: str, user_id: str = OWNER, **overrides: object) -> ScoutDocument:
    return ScoutDocument.model_validate(
        {
            "user_id": user_id,
            "integration_id": "linear",
            "status": ScoutStatus.NOTHING_TO_WATCH,
            "tool_fingerprint": fingerprint,
            "learned_at": _START,
            **overrides,
        }
    )


def _recipe(user_id: str | None = None, fingerprint: str = "fp-1") -> ScoutRecipeDocument:
    return ScoutRecipeDocument(
        integration_id="linear", tool_fingerprint=fingerprint, user_id=user_id, learned_at=_START
    )


_WATCH = ScoutWatch(
    playbook=PlaybookBody(
        description="Read the issues assigned to the user",
        steps=[ToolStep(id="issues", tool="LINEAR_LIST_ISSUES", args={})],
        result_brief="List them",
    ),
    criteria=ScoutCriteria(needs_you="assigned", important="urgent", leave_out="done"),
)


class TestScouts:
    async def test_a_scout_reads_back_whole(self, scouts, recipes):
        recipe = await recipes.store(_recipe())
        scout = _scout(
            "fp-1",
            status=ScoutStatus.WATCHING,
            recipe_id=recipe.id,
            failed_learns=2,
            next_learn_at=_START + _DAY,
            failed_replays=1,
        )

        await scouts.replace(scout)

        found = await scouts.find_for(OWNER, "linear")
        assert found is not None
        assert found == scout.model_copy(update={"id": found.id})

    async def test_a_scout_stored_any_way_is_replaced_not_duplicated(self, scouts):
        await scouts.create(_scout("fp-1"))
        await scouts.create(_scout("fp-1", user_id=SOMEONE_ELSE))

        await scouts.replace(_scout("fp-2", failed_learns=3))

        [owned] = await scouts.list_for_user(OWNER)
        assert (owned.tool_fingerprint, owned.failed_learns) == ("fp-2", 3)
        assert [s.tool_fingerprint for s in await scouts.list_for_user(SOMEONE_ELSE)] == ["fp-1"]

    async def test_a_relearn_replaces_the_one_scout_per_integration(self, scouts):
        await scouts.replace(_scout("fp-1"))
        await scouts.replace(_scout("fp-2"))

        stored = await scouts.list_for_user(OWNER)
        assert [s.tool_fingerprint for s in stored] == ["fp-2"]
        found = await scouts.find_for(OWNER, "linear")
        assert found is not None and found.status is ScoutStatus.NOTHING_TO_WATCH
        assert await scouts.find_for(SOMEONE_ELSE, "linear") is None
        assert await scouts.delete_for(SOMEONE_ELSE, "linear") == 0
        assert await scouts.delete_for(OWNER, "linear") == 1
        assert await scouts.find_for(OWNER, "linear") is None

    async def test_a_scout_is_found_and_deleted_by_its_own_integration_only(self, scouts):
        await scouts.replace(_scout("fp-1"))
        await scouts.replace(_scout("fp-2", integration_id="github"))

        found = await scouts.find_for(OWNER, "github")
        assert found is not None and found.tool_fingerprint == "fp-2"
        linear = await scouts.find_for(OWNER, "linear")
        assert linear is not None and linear.tool_fingerprint == "fp-1"
        assert await scouts.delete_for(OWNER, "github") == 1
        remaining = await scouts.find_for(OWNER, "linear")
        assert remaining is not None and remaining.tool_fingerprint == "fp-1"

    async def test_a_relearn_keeps_the_scouts_id(self, scouts):
        await scouts.replace(_scout("fp-1"))
        [first] = await scouts.list_for_user(OWNER)

        await scouts.replace(_scout("fp-2"))

        [again] = await scouts.list_for_user(OWNER)
        assert again.id == first.id

    async def test_a_second_scout_for_one_integration_is_refused(self, scouts):
        await scouts.create(_scout("fp-1"))

        with pytest.raises(AlreadyExistsError):
            await scouts.create(_scout("fp-2"))


class TestScoutRecipes:
    async def test_only_a_shared_recipe_is_found_for_adoption(self, recipes):
        await recipes.store(_recipe(user_id=OWNER))
        assert await recipes.find_shared("linear", "fp-1") is None

        shared = await recipes.store(_recipe())

        assert await recipes.find_shared("linear", "fp-1") == shared
        assert await recipes.find_shared("linear", "fp-2") is None

    async def test_a_recipe_reads_back_with_its_watch(self, recipes):
        stored = await recipes.store(_recipe().model_copy(update={"watch": _WATCH}))

        assert stored == _recipe().model_copy(update={"id": stored.id, "watch": _WATCH})
        assert await recipes.get(stored.id) == stored

    async def test_a_relearn_replaces_the_recipe_in_place_and_clears_its_failures(
        self, recipes, pg_engine: AsyncEngine
    ):
        first = await recipes.store(_recipe().model_copy(update={"watch": _WATCH}))
        await recipes.add_failed_user(first.id, U1)

        again = await recipes.store(_recipe().model_copy(update={"learned_at": _START + _DAY}))

        assert again.id == first.id
        assert (again.learned_at, again.watch, again.failed_user_ids) == (
            _START + _DAY,
            None,
            set(),
        )
        async with pg_engine.connect() as connection:
            count = await connection.scalar(text("SELECT count(*) FROM scout_recipes"))
        assert count == 1

    async def test_two_shared_recipes_for_one_tool_list_are_one(self, recipes):
        first = await recipes.store(_recipe())

        assert (await recipes.store(_recipe())).id == first.id
        assert (await recipes.store(_recipe(user_id=OWNER))).id != first.id

    async def test_a_recipe_stored_with_failed_users_keeps_them(self, recipes):
        recipe = _recipe().model_copy(update={"failed_user_ids": {U1, U2}})

        stored = await recipes.store(recipe)

        assert stored.failed_user_ids == {U1, U2}
        assert (await recipes.get(stored.id)).failed_user_ids == {U1, U2}

    async def test_a_recipe_that_cannot_be_read_back_after_storing_is_an_error(
        self, recipes, monkeypatch
    ):
        monkeypatch.setattr(recipes, "get", AsyncMock(return_value=None))

        with pytest.raises(RepositoryError, match=r"scout recipe \w{24} vanished mid-store"):
            await recipes.store(_recipe())

    async def test_each_failing_user_counts_once(self, recipes):
        recipe = await recipes.store(_recipe())

        await recipes.add_failed_user(recipe.id, U1)
        await recipes.add_failed_user(recipe.id, U1)
        counted = await recipes.add_failed_user(recipe.id, U2)

        assert counted is not None and counted.failed_user_ids == {U1, U2}
        other = await recipes.store(_recipe(fingerprint="fp-2"))
        assert (await recipes.get(other.id)).failed_user_ids == set()

    async def test_failing_a_recipe_that_is_gone_returns_none(self, recipes):
        assert await recipes.add_failed_user(new_object_id(), U1) is None


class TestScoutsOnARecipe:
    async def test_the_users_on_a_recipe_are_counted_across_every_user(self, scouts, recipes):
        r1 = await recipes.store(_recipe())
        r2 = await recipes.store(_recipe(fingerprint="fp-2"))
        for user_id in (U1, U2):
            await scouts.replace(_scout("fp-1", user_id, recipe_id=r1.id))
        await scouts.replace(_scout("fp-2", U3, recipe_id=r2.id))

        assert await scouts.count_on_recipe(r1.id) == 2
        assert await scouts.count_on_recipe(r2.id) == 1
