"""Contract tests for the scout store and signal memory against real Mongo update semantics."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

from bson import ObjectId
from pymongo.errors import DuplicateKeyError
import pytest

from app.constants.scouts import SIGNAL_MEMORY_RETENTION
from app.db.mongodb import indexes
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.scout_recipes import ScoutRecipesRepository
from app.db.repositories.scouts import ScoutsRepository
from app.db.repositories.signal_memory import SignalMemoryRepository
from app.models.scout_models import ScoutDocument, ScoutRecipeDocument, ScoutStatus, Signal
from tests.contracts.conftest import fixture_sibling

_START = datetime(2026, 10, 20, 7, 0, tzinfo=UTC)
_DAY = timedelta(days=1)


def _signal(external_id: str, state: str | None, integration_id: str = "linear") -> Signal:
    return Signal(
        integration_id=integration_id,
        app="Linear",
        external_id=external_id,
        kind="issue",
        title=f"Issue {external_id}",
        state=state,
    )


@pytest.fixture
def memory(raw_collection) -> SignalMemoryRepository:
    return SignalMemoryRepository()


@pytest.fixture
def scouts(raw_collection) -> ScoutsRepository:
    return ScoutsRepository()


class TestSignalMemory:
    async def test_a_sighting_keeps_first_seen_and_tracks_the_latest_state(self, memory):
        await memory.record_seen("owner", [_signal("1", "Todo")], _START)
        await memory.record_seen("owner", [_signal("1", "Done")], _START + timedelta(days=2))

        [remembered] = await memory.find_for("owner", [_signal("1", None)])

        assert (remembered.first_seen, remembered.last_state, remembered.times_shown) == (
            _START,
            "Done",
            0,
        )

    async def test_every_sighting_stamps_when_it_was_last_seen(self, memory):
        """last_seen is what the retention TTL expires a memory by."""
        await memory.record_seen("owner", [_signal("1", "Todo")], _START)
        await memory.record_seen("owner", [_signal("1", "Done")], _START + timedelta(days=2))

        [remembered] = await memory.find_for("owner", [_signal("1", None)])

        assert remembered.model_dump()["last_seen"] == _START + timedelta(days=2)

    async def test_a_memory_no_brief_has_seen_for_the_retention_expires(
        self, raw_collection, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(indexes, "get_async_collection", lambda name: raw_collection)

        await indexes.create_signal_memory_indexes()

        ttl = {
            index["name"]: index.get("expireAfterSeconds")
            async for index in raw_collection.list_indexes()
        }["last_seen_ttl"]
        assert ttl == SIGNAL_MEMORY_RETENTION.total_seconds()

    async def test_a_brief_records_all_its_sightings_in_one_write(
        self, memory, raw_collection, monkeypatch: pytest.MonkeyPatch
    ):
        writes: list[int] = []
        bulk_write = raw_collection.bulk_write

        async def counted(requests, **kwargs):
            writes.append(len(requests))
            return await bulk_write(requests, **kwargs)

        monkeypatch.setattr(raw_collection, "bulk_write", counted)
        signals = [_signal(str(n), "Todo") for n in range(5)]

        await memory.record_seen("owner", signals, _START)

        assert writes == [5]
        assert len(await memory.find_for("owner", signals)) == 5

    async def test_one_sighting_that_fails_to_write_does_not_drop_the_rest(
        self, memory, raw_collection
    ):
        await raw_collection.create_index("external_id", unique=True)
        await memory.record_seen("someone-else", [_signal("1", "Todo")], _START)

        with pytest.raises(AlreadyExistsError):
            await memory.record_seen("owner", [_signal("1", "Todo"), _signal("2", "Todo")], _START)

        assert [m.external_id for m in await memory.find_for("owner", [_signal("2", None)])] == [
            "2"
        ]

    async def test_marking_shown_counts_each_delivery_for_that_user_only(self, memory):
        signals = [_signal("1", "Todo"), _signal("2", "Todo")]
        await memory.record_seen("owner", signals, _START)
        await memory.record_seen("someone-else", signals, _START)

        await memory.mark_shown("owner", signals[:1], _START + timedelta(days=1))
        await memory.mark_shown("owner", signals[:1], _START + timedelta(days=2))

        owned = {m.external_id: m for m in await memory.find_for("owner", signals)}
        assert (owned["1"].times_shown, owned["1"].last_shown) == (2, _START + timedelta(days=2))
        assert (owned["2"].times_shown, owned["2"].last_shown) == (0, None)
        assert all(m.times_shown == 0 for m in await memory.find_for("someone-else", signals))

    async def test_forgetting_an_integration_leaves_the_others(self, memory):
        await memory.record_seen(
            "owner", [_signal("1", "Todo"), _signal("9", "Open", "github")], _START
        )

        assert await memory.delete_for_integration("owner", "linear") == 1

        assert [m.integration_id for m in await memory.list_for_user("owner")] == ["github"]


def _scout(fingerprint: str, user_id: str = "owner") -> ScoutDocument:
    return ScoutDocument(
        user_id=user_id,
        integration_id="linear",
        status=ScoutStatus.NOTHING_TO_WATCH,
        tool_fingerprint=fingerprint,
        learned_at=_START,
    )


class TestScouts:
    async def test_a_scout_stored_any_way_is_replaced_not_duplicated(self, scouts, raw_collection):
        await scouts.create(_scout("fp-1"))
        await scouts.create(_scout("fp-1", user_id="someone-else"))

        await scouts.replace(_scout("fp-2"))

        assert [s.tool_fingerprint for s in await scouts.list_for_user("owner")] == ["fp-2"]
        assert [s.tool_fingerprint for s in await scouts.list_for_user("someone-else")] == ["fp-1"]

    async def test_a_replaced_scout_is_stored_under_mongos_own_id_only(
        self, scouts, raw_collection
    ):
        await scouts.replace(_scout("fp-1"))

        [stored] = await raw_collection.find({}).to_list(None)
        assert "id" not in stored

    async def test_a_relearn_replaces_the_one_scout_per_integration(self, scouts):
        await scouts.replace(_scout("fp-1"))
        await scouts.replace(_scout("fp-2"))

        stored = await scouts.list_for_user("owner")
        assert [s.tool_fingerprint for s in stored] == ["fp-2"]
        found = await scouts.find_for("owner", "linear")
        assert found is not None and found.status is ScoutStatus.NOTHING_TO_WATCH
        assert await scouts.find_for("someone-else", "linear") is None
        assert await scouts.delete_for("owner", "linear") == 1


def _recipe(user_id: str | None = None, fingerprint: str = "fp-1") -> ScoutRecipeDocument:
    return ScoutRecipeDocument(
        integration_id="linear", tool_fingerprint=fingerprint, user_id=user_id, learned_at=_START
    )


@pytest.fixture
async def recipes(raw_collection, monkeypatch) -> AsyncIterator[ScoutRecipesRepository]:
    """Return the repository over a collection carrying the unique key index production builds."""
    scouts = fixture_sibling(raw_collection, "scouts")
    named = {"scout_recipes": raw_collection, "scouts": scouts}
    monkeypatch.setattr(indexes, "get_async_collection", named.__getitem__)
    await indexes.create_scout_indexes()
    yield ScoutRecipesRepository()
    await scouts.drop()


class TestScoutRecipes:
    async def test_only_a_shared_recipe_is_found_for_adoption(self, recipes):
        await recipes.store(_recipe(user_id="owner"))
        assert await recipes.find_shared("linear", "fp-1") is None

        shared = await recipes.store(_recipe())

        assert await recipes.find_shared("linear", "fp-1") == shared
        assert await recipes.find_shared("linear", "fp-2") is None

    async def test_a_recipe_is_stored_as_its_fields_under_mongos_own_id_only(
        self, recipes, raw_collection
    ):
        await recipes.store(_recipe(user_id="owner"))

        [stored] = await raw_collection.find({}).to_list(None)
        assert set(stored) == {"_id"} | set(ScoutRecipeDocument.model_fields) - {"id"}

    async def test_a_relearn_replaces_the_recipe_in_place_and_clears_its_failures(
        self, recipes, raw_collection
    ):
        first = await recipes.store(_recipe())
        await recipes.add_failed_user(first.id, "u1")

        again = await recipes.store(_recipe().model_copy(update={"learned_at": _START + _DAY}))

        assert again.id == first.id
        assert (again.learned_at, again.failed_user_ids) == (_START + _DAY, [])
        assert await raw_collection.count_documents({}) == 1

    async def test_each_failing_user_counts_once(self, recipes):
        recipe = await recipes.store(_recipe())

        await recipes.add_failed_user(recipe.id, "u1")
        counted = await recipes.add_failed_user(recipe.id, "u1")
        counted = await recipes.add_failed_user(recipe.id, "u2")

        assert counted is not None and counted.failed_user_ids == ["u1", "u2"]

    async def test_failing_a_recipe_that_is_gone_returns_none(self, recipes):
        assert await recipes.add_failed_user(str(ObjectId()), "u1") is None

    async def test_one_recipe_per_key_even_when_written_behind_the_repository(
        self, recipes, raw_collection
    ):
        await recipes.store(_recipe())

        with pytest.raises(DuplicateKeyError):
            await raw_collection.insert_one(_recipe().model_dump(exclude={"id"}))


class TestScoutsOnARecipe:
    async def test_the_users_on_a_recipe_are_counted_across_every_user(self, scouts):
        for user_id in ("a", "b"):
            await scouts.replace(_scout("fp-1", user_id).model_copy(update={"recipe_id": "r1"}))
        await scouts.replace(_scout("fp-1", "c").model_copy(update={"recipe_id": "r2"}))

        assert await scouts.count_on_recipe("r1") == 2
