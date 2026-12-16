"""A watching scout replays the watch its recipe holds, and fails loud when there is none to replay."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from tests.factories import make_user_id

from app.db.repositories.scout_recipes import scout_recipes_repository
from app.db.repositories.scouts import scouts_repository
from app.models.playbook_models import PlaybookBody, ToolStep
from app.models.scout_models import (
    ScoutCriteria,
    ScoutDocument,
    ScoutRecipeDocument,
    ScoutStatus,
    ScoutWatch,
)
from app.services.briefing.scouts.recipes import Relearn, recipe_failed, store_learned, watch_of

USER_ID = make_user_id()
_LEARNED_AT = datetime(2026, 10, 1, tzinfo=UTC)
_WATCH = ScoutWatch(
    playbook=PlaybookBody(
        description="open issues",
        steps=[ToolStep(id="assigned", tool="list_issues")],
        result_brief="-",
    ),
    sources=[],
    criteria=ScoutCriteria(
        needs_you="assigned to the user", important="due soon", leave_out="done"
    ),
)
_SCOUT = ScoutDocument(
    user_id=USER_ID,
    integration_id="linear",
    status=ScoutStatus.WATCHING,
    tool_fingerprint="fp-1",
    recipe_id="41c790c31c71bddfc94d27c8",
    learned_at=_LEARNED_AT,
)


def _recipe(watch: ScoutWatch | None) -> ScoutRecipeDocument:
    return ScoutRecipeDocument(
        id="41c790c31c71bddfc94d27c8",
        integration_id="linear",
        tool_fingerprint="fp-1",
        watch=watch,
        learned_at=_LEARNED_AT,
    )


async def test_a_watching_scout_replays_the_watch_its_recipe_holds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get = AsyncMock(return_value=_recipe(_WATCH))
    monkeypatch.setattr(scout_recipes_repository, "get", get)

    assert await watch_of(_SCOUT) == _WATCH
    get.assert_awaited_once_with("41c790c31c71bddfc94d27c8")


@pytest.mark.parametrize("recipe", [None, _recipe(None)], ids=["recipe_gone", "no_watch"])
async def test_a_recipe_with_no_watch_to_replay_fails_loud(
    monkeypatch: pytest.MonkeyPatch, recipe: ScoutRecipeDocument | None
) -> None:
    monkeypatch.setattr(scout_recipes_repository, "get", AsyncMock(return_value=recipe))

    with pytest.raises(LookupError) as raised:
        await watch_of(_SCOUT)

    assert str(raised.value) == "scout recipe 41c790c31c71bddfc94d27c8 holds no watch to replay"


async def test_a_watching_scout_that_names_no_recipe_fails_loud() -> None:
    unnamed = _SCOUT.model_copy(update={"recipe_id": None})

    with pytest.raises(ValueError) as raised:
        await watch_of(unnamed)

    assert str(raised.value) == "a watching linear scout names no recipe to replay"


async def test_a_learn_stores_its_recipe_and_gives_the_learner_a_scout_naming_the_stored_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    learned = _recipe(_WATCH).model_copy(update={"id": None})
    store = AsyncMock(return_value=_recipe(_WATCH))
    replace = AsyncMock()
    monkeypatch.setattr(scout_recipes_repository, "store", store)
    monkeypatch.setattr(scouts_repository, "replace", replace)

    scout = await store_learned(USER_ID, learned)

    store.assert_awaited_once_with(learned)
    replace.assert_awaited_once_with(scout)
    assert scout.recipe_id == "41c790c31c71bddfc94d27c8"
    assert scout.status == ScoutStatus.WATCHING
    assert scout.user_id == USER_ID
    assert scout.learned_at == _LEARNED_AT


@pytest.mark.parametrize(
    ("failed_before", "users", "expected"),
    [
        (set(), 5, Relearn.PRIVATE),
        ({"u1"}, 5, Relearn.PRIVATE),
        ({"u1", "u2"}, 5, Relearn.RECIPE),
        (set(), 1, Relearn.RECIPE),
        ({"u1"}, 2, Relearn.RECIPE),
    ],
    ids=["first_of_five", "second_of_five", "third_of_five", "only_user", "all_users_of_two"],
)
async def test_a_failed_replay_may_replace_the_recipe_only_once_enough_of_its_users_failed_it(
    monkeypatch: pytest.MonkeyPatch, failed_before: set[str], users: int, expected: Relearn
) -> None:
    counted = _recipe(_WATCH).model_copy(update={"failed_user_ids": {*failed_before, USER_ID}})
    add = AsyncMock(return_value=counted)
    monkeypatch.setattr(scout_recipes_repository, "add_failed_user", add)
    monkeypatch.setattr(scouts_repository, "count_on_recipe", AsyncMock(return_value=users))

    assert await recipe_failed(_SCOUT) is expected
    add.assert_awaited_once_with("41c790c31c71bddfc94d27c8", USER_ID)


async def test_failing_a_recipe_that_vanished_fails_loud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scout_recipes_repository, "add_failed_user", AsyncMock(return_value=None))

    with pytest.raises(LookupError):
        await recipe_failed(_SCOUT)
