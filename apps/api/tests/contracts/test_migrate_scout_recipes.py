"""The scout recipes migration against real Mongo and Postgres: every scout stored with its own watch moves onto a recipe."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorCollection
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.mongodb import indexes
from app.db.repositories.scout_recipes import scout_recipes_repository
from app.db.repositories.scouts import scouts_repository
from app.db.repositories.users import user_repository
from app.models.playbook_models import PlaybookBody, ToolStep
from app.models.scout_models import (
    ScoutCriteria,
    ScoutRecipeDocument,
    ScoutWatch,
    SignalFields,
    SignalSource,
)
from app.models.user_models import UserDocument
from app.services.briefing.scouts.recipes import watch_of
from scripts import migrate_scout_recipes as script
from tests.contracts.conftest import fixture_sibling

ADA = str(ObjectId())
BOB = str(ObjectId())
_LEARNED = datetime(2026, 11, 1, tzinfo=UTC)
_CRITERIA = ScoutCriteria(needs_you="assigned to the user", important="due soon", leave_out="done")
_SOURCE = SignalSource(
    step_id="mine", kind="issue", fields=SignalFields(external_id="id", title="title")
)


def _watch(**args: Any) -> ScoutWatch:
    step = ToolStep(id="mine", tool="LINEAR_LIST_ISSUES", args=args)
    return ScoutWatch(
        playbook=PlaybookBody(description="open issues", steps=[step], result_brief="-"),
        sources=[_SOURCE],
        criteria=_CRITERIA,
    )


_SHAREABLE = _watch(assignee="me", state="open", first=50)
#: An id the learn read from the learner's own workspace, frozen as a literal.
_PERSONAL = _watch(team_id="team-7f3", first=50)


@pytest.fixture
async def recipes(
    raw_collection: AsyncIOMotorCollection, pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncIOMotorCollection]:
    """Wire the script and the app onto per-test scouts and scout_recipes, with their real indexes, and seed the two learners as users."""
    named = {
        "scouts": raw_collection,
        "scout_recipes": fixture_sibling(raw_collection, "scout_recipes"),
    }
    monkeypatch.setattr("app.db.repositories.base.get_async_collection", named.__getitem__)
    monkeypatch.setattr(indexes, "get_async_collection", named.__getitem__)
    monkeypatch.setattr(script, "scouts_collection", named["scouts"])
    monkeypatch.setattr(script, "recipes_collection", named["scout_recipes"])
    await indexes.create_scout_indexes()
    await user_repository.create(UserDocument(id=ADA, email="ada@example.com", name="Ada"))
    await user_repository.create(UserDocument(id=BOB, email="bob@example.com", name="Bob"))
    yield named["scout_recipes"]
    await named["scout_recipes"].drop()
    await user_repository.delete(ADA)
    await user_repository.delete(BOB)


async def _seed(
    scouts: AsyncIOMotorCollection,
    user: str,
    watch: ScoutWatch | None,
    *,
    status: str = "watching",
    learned_at: datetime = _LEARNED,
) -> None:
    """Store a scout the way the release before recipes wrote it: its watch on the scout itself."""
    own = watch.model_dump(mode="python") if watch is not None else {"playbook": None}
    await scouts.insert_one(
        {
            "user_id": user,
            "integration_id": "linear",
            "status": status,
            "tool_fingerprint": "fp-1",
            "learned_at": learned_at,
            "failed_learns": 0,
            "next_learn_at": None,
            "failed_replays": 2,
            **own,
        }
    )


async def _recipe_of(user: str) -> ScoutRecipeDocument:
    scout = await scouts_repository.find_for(user, "linear")
    assert scout is not None and scout.recipe_id is not None
    recipe = await scout_recipes_repository.get(scout.recipe_id)
    assert recipe is not None
    return recipe


class TestMigrate:
    async def test_a_shareable_scout_moves_onto_a_recipe_every_user_adopts(
        self, raw_collection: AsyncIOMotorCollection, recipes: AsyncIOMotorCollection
    ) -> None:
        await _seed(raw_collection, ADA, _SHAREABLE)

        assert await script.migrate(apply=True) == 1

        recipe = await _recipe_of(ADA)
        assert (recipe.user_id, recipe.watch, recipe.learned_at) == (None, _SHAREABLE, _LEARNED)
        assert await scout_recipes_repository.find_shared("linear", "fp-1") == recipe
        scout = await scouts_repository.find_for(ADA, "linear")
        assert scout is not None and await watch_of(scout) == _SHAREABLE
        assert scout.failed_replays == 2

    async def test_a_scout_naming_an_id_from_its_learners_workspace_stays_theirs(
        self, raw_collection: AsyncIOMotorCollection, recipes: AsyncIOMotorCollection
    ) -> None:
        await _seed(raw_collection, ADA, _PERSONAL)

        assert await script.migrate(apply=True) == 1

        recipe = await _recipe_of(ADA)
        assert (recipe.user_id, recipe.watch) == (ADA, _PERSONAL)
        assert await scout_recipes_repository.find_shared("linear", "fp-1") is None

    async def test_a_scout_naming_its_learners_own_email_stays_theirs(
        self, raw_collection: AsyncIOMotorCollection, recipes: AsyncIOMotorCollection
    ) -> None:
        await _seed(raw_collection, ADA, _watch(assignee="Ada@Example.com"))

        await script.migrate(apply=True)

        assert (await _recipe_of(ADA)).user_id == ADA

    async def test_the_newest_learn_of_a_key_becomes_the_shared_recipe_both_users_name(
        self, raw_collection: AsyncIOMotorCollection, recipes: AsyncIOMotorCollection
    ) -> None:
        newer = _watch(assignee="me", first=20)
        await _seed(raw_collection, ADA, _SHAREABLE)
        await _seed(raw_collection, BOB, newer, learned_at=datetime(2026, 11, 20, tzinfo=UTC))

        assert await script.migrate(apply=True) == 2

        assert await recipes.count_documents({}) == 1
        assert await _recipe_of(ADA) == await _recipe_of(BOB)
        assert (await _recipe_of(ADA)).watch == newer

    async def test_a_shared_recipe_already_stored_is_adopted_and_never_overwritten(
        self, raw_collection: AsyncIOMotorCollection, recipes: AsyncIOMotorCollection
    ) -> None:
        current = await scout_recipes_repository.store(
            ScoutRecipeDocument(
                integration_id="linear",
                tool_fingerprint="fp-1",
                watch=_PERSONAL,
                learned_at=_LEARNED,
            )
        )
        await _seed(raw_collection, ADA, _SHAREABLE)

        await script.migrate(apply=True)

        assert await _recipe_of(ADA) == current

    async def test_a_scout_with_nothing_to_watch_names_a_shared_empty_recipe(
        self, raw_collection: AsyncIOMotorCollection, recipes: AsyncIOMotorCollection
    ) -> None:
        await _seed(raw_collection, ADA, None, status="nothing_to_watch")

        assert await script.migrate(apply=True) == 1

        recipe = await _recipe_of(ADA)
        assert (recipe.user_id, recipe.watch) == (None, None)

    async def test_a_scout_whose_learner_is_gone_is_never_shared(
        self, raw_collection: AsyncIOMotorCollection, recipes: AsyncIOMotorCollection
    ) -> None:
        gone = str(ObjectId())
        await _seed(raw_collection, gone, _SHAREABLE)

        await script.migrate(apply=True)

        assert (await _recipe_of(gone)).user_id == gone

    async def test_a_failed_learn_and_an_adopted_scout_are_left_alone_so_a_rerun_is_safe(
        self, raw_collection: AsyncIOMotorCollection, recipes: AsyncIOMotorCollection
    ) -> None:
        await _seed(raw_collection, ADA, None, status="learn_failed")
        await _seed(raw_collection, BOB, _SHAREABLE)
        await script.migrate(apply=True)

        assert await script.migrate(apply=True) == 0

        assert await recipes.count_documents({}) == 1
        failed = await raw_collection.find_one({"user_id": ADA})
        assert failed is not None and "recipe_id" not in failed

    async def test_the_previous_release_still_finds_its_own_watch(
        self, raw_collection: AsyncIOMotorCollection, recipes: AsyncIOMotorCollection
    ) -> None:
        await _seed(raw_collection, ADA, _SHAREABLE)

        await script.migrate(apply=True)

        row = await raw_collection.find_one({"user_id": ADA})
        assert row is not None
        assert ScoutWatch.model_validate(row) == _SHAREABLE

    async def test_a_dry_run_counts_and_changes_nothing(
        self, raw_collection: AsyncIOMotorCollection, recipes: AsyncIOMotorCollection
    ) -> None:
        await _seed(raw_collection, ADA, _SHAREABLE)

        assert await script.migrate(apply=False) == 1

        assert await recipes.count_documents({}) == 0
        assert await raw_collection.count_documents({"recipe_id": {"$exists": True}}) == 0


class TestContract:
    async def test_it_adopts_stragglers_then_drops_every_scouts_own_watch(
        self, raw_collection: AsyncIOMotorCollection, recipes: AsyncIOMotorCollection
    ) -> None:
        await _seed(raw_collection, ADA, _SHAREABLE)
        await _seed(raw_collection, BOB, None, status="learn_failed")

        assert await script.contract(apply=True) == 2

        for user in (ADA, BOB):
            row = await raw_collection.find_one({"user_id": user})
            assert row is not None
            assert not {"playbook", "sources", "criteria"} & row.keys()
        scout = await scouts_repository.find_for(ADA, "linear")
        assert scout is not None and await watch_of(scout) == _SHAREABLE
