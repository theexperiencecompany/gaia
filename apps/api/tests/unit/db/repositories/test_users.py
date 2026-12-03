"""Hermetic unit tests for UserRepository's raw-update writes and cache eviction.

A user document deleted from Mongo while its entity cache entry was still
live kept authenticating: reads were served from cache while every write
matched no document (PATCH /onboarding/preferences answered 404 "user not
found"). The base raw-update seam now evicts the targeted entity key when
the write matches nothing, so the next auth read misses, re-reads Mongo and
401s honestly. The driver is mocked at
app.db.repositories.base.get_async_collection, the single seam every read
and write in the base repository goes through.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from bson import ObjectId
from pymongo import ReturnDocument
import pytest
import time_machine

from app.constants import hil as hil_constants
from app.constants.cache import REPO_GLOBAL_SCOPE
from app.constants.first_steps import (
    FIRST_STEPS_COLLAPSED_AT_FIELD,
    FIRST_STEPS_COLLAPSED_FIELD,
)
from app.constants.user_activity import DORMANT_AFTER, IDLE_AFTER, ActivityStatus
from app.db.repositories.users import UserRepository
from app.models import hil_models
from app.models.quiet_hours_models import QuietHours
from app.models.user_activity_models import UserActivityDates
from app.models.user_models import OnboardingPreferences, StartingJobs, UserDocument
from app.utils.errors import AppError
from shared.py.analytics.catalog.onboarding import OnboardingStep
from tests.helpers import captured_wide_event

USER_ID = "68d1f8a2c3b4a5d6e7f80912"
NOW = datetime(2026, 9, 2, 9, 0, tzinfo=UTC)


def _raw() -> dict[str, Any]:
    return {
        "_id": ObjectId(USER_ID),
        "email": "deleted@example.com",
        "created_at": NOW,
        "updated_at": NOW,
    }


@pytest.fixture
def collection() -> Iterator[MagicMock]:
    mock = MagicMock()
    mock.find_one_and_update = AsyncMock(return_value=None)
    with patch("app.db.repositories.base.get_async_collection", return_value=mock):
        yield mock


@pytest.fixture
def repo() -> UserRepository:
    return UserRepository()


def _evict_spy(repo: UserRepository) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    async def _cache_evict(scope: str, doc_id: str) -> None:
        calls.append((scope, doc_id))

    repo._cache_evict = _cache_evict  # type: ignore[method-assign]  # test observes the invalidation seam
    return calls


class TestUpdateOnboardingPreferences:
    async def test_a_write_matching_no_user_evicts_that_user_s_cache_entry(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        evictions = _evict_spy(repo)

        result = await repo.update_onboarding_preferences(
            USER_ID, OnboardingPreferences(profession="engineer")
        )

        assert result is None
        assert evictions == [(REPO_GLOBAL_SCOPE, USER_ID)]

    async def test_a_matching_write_does_not_evict_the_entity_key(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        collection.find_one_and_update = AsyncMock(return_value=_raw())
        evictions = _evict_spy(repo)

        result = await repo.update_onboarding_preferences(
            USER_ID, OnboardingPreferences(profession="engineer")
        )

        assert result is not None
        assert evictions == []


def _update_call(collection: MagicMock) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Return the single find_one_and_update call's filter, update document and kwargs."""
    collection.find_one_and_update.assert_awaited_once()
    args, kwargs = collection.find_one_and_update.await_args
    return args[0], args[1], kwargs


class TestSetFirstStepsCollapsed:
    """set_first_steps_collapsed — the checklist's only persisted state.

    The service tier mocks this method away, so what it writes and what its
    boolean means are only visible here. The return value is the 404 signal:
    it says whether a user document was there to write to, not whether the
    stored value changed — collapsing an already-collapsed checklist is a
    success, not a miss.
    """

    async def test_stamps_the_collapse_and_when_it_happened(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        """The stamp is tz-aware UTC, or a local-clock stamp lands in the document silently shifted by the writing machine's offset."""
        collection.find_one_and_update = AsyncMock(return_value=_raw())

        await repo.set_first_steps_collapsed(USER_ID, True)

        filter_, update, _kwargs = _update_call(collection)
        assert filter_ == {"_id": ObjectId(USER_ID)}
        assert update["$set"][FIRST_STEPS_COLLAPSED_FIELD] is True
        stamped = update["$set"][FIRST_STEPS_COLLAPSED_AT_FIELD]
        assert isinstance(stamped, datetime)
        assert stamped.tzinfo is UTC

    async def test_expanding_clears_the_timestamp_rather_than_leaving_the_old_one(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        """A stale collapsed_at under collapsed: False would read as a checklist collapsed at a time it was open."""
        collection.find_one_and_update = AsyncMock(return_value=_raw())

        await repo.set_first_steps_collapsed(USER_ID, False)

        _filter, update, _kwargs = _update_call(collection)
        assert update["$set"][FIRST_STEPS_COLLAPSED_FIELD] is False
        assert update["$set"][FIRST_STEPS_COLLAPSED_AT_FIELD] is None

    async def test_touches_nothing_but_the_collapse_and_the_write_clock(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        collection.find_one_and_update = AsyncMock(return_value=_raw())

        await repo.set_first_steps_collapsed(USER_ID, True)

        _filter, update, _kwargs = _update_call(collection)
        assert set(update) == {"$set"}
        assert set(update["$set"]) == {
            FIRST_STEPS_COLLAPSED_FIELD,
            FIRST_STEPS_COLLAPSED_AT_FIELD,
            "updated_at",
        }

    async def test_reads_back_the_before_image_so_the_cache_is_never_seeded(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        """The base treats an after read-back as cacheable, so this write reads the before image to force eviction instead of a stale cache."""
        collection.find_one_and_update = AsyncMock(return_value=_raw())
        evictions = _evict_spy(repo)

        await repo.set_first_steps_collapsed(USER_ID, True)

        _filter, _update, kwargs = _update_call(collection)
        assert kwargs["return_document"] is ReturnDocument.BEFORE
        assert evictions == [(REPO_GLOBAL_SCOPE, USER_ID)]

    async def test_asks_the_base_for_the_before_image_with_a_real_boolean(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        """_apply_raw_update declares return_document: bool and branches on it twice, so a non-boolean would only ride on truthiness by luck."""
        seen: dict[str, object] = {}

        async def _spy(*_args: object, **kwargs: object) -> None:
            seen.update(kwargs)

        repo._apply_raw_update = _spy  # type: ignore[method-assign]  # test observes the base seam

        await repo.set_first_steps_collapsed(USER_ID, True)

        assert seen["return_document"] is False

    async def test_reports_the_user_was_there_to_write_to(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        collection.find_one_and_update = AsyncMock(return_value=_raw())

        assert await repo.set_first_steps_collapsed(USER_ID, True) is True

    async def test_reports_a_missing_user_so_the_endpoint_can_404(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        assert await repo.set_first_steps_collapsed(USER_ID, True) is False


class TestClearNameIfUnchanged:
    async def test_unsets_only_a_name_still_equal_to_the_scanned_one_reading_the_before_image(
        self, repo: UserRepository
    ) -> None:
        seen: list[tuple[object, ...]] = []

        async def _spy(filter_: object, update: object, **kwargs: object) -> None:
            seen.append((filter_, update, kwargs))

        repo._apply_raw_update = _spy  # type: ignore[method-assign]  # test observes the base seam

        assert await repo.clear_name_if_unchanged(USER_ID, "Ann Lee") is False
        assert seen == [
            (
                {"_id": ObjectId(USER_ID), "name": "Ann Lee"},
                {"$unset": {"name": ""}},
                {"return_document": False},
            )
        ]


class _Cursor:
    """A Motor cursor over raw documents: chainable, awaitable to a list, async-iterable."""

    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, *_: object) -> _Cursor:
        return self

    def skip(self, *_: object) -> _Cursor:
        return self

    def limit(self, *_: object) -> _Cursor:
        return self

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        return self._docs

    def __aiter__(self) -> AsyncIterator[dict[str, Any]]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[dict[str, Any]]:
        for doc in self._docs:
            yield doc


def _good(email: str) -> dict[str, Any]:
    return {
        "_id": ObjectId(),
        "email": email,
        "created_at": NOW,
        "updated_at": NOW,
        "last_active_at": NOW,
    }


@pytest.mark.parametrize(
    "read",
    [
        lambda repo: repo.find_nurture_candidates(NOW),
        lambda repo: repo.find_by_activity_status(ActivityStatus.IDLE),
        lambda repo: repo.find_stuck_personalization(NOW),
    ],
    ids=["nurture", "activity_status", "stuck_personalization"],
)
async def test_a_cohort_read_skips_one_malformed_row_and_keeps_the_rest(
    repo: UserRepository, collection: MagicMock, read: Callable[[UserRepository], Awaitable[Any]]
) -> None:
    """A legacy onboarding value of the wrong type raised above every per-user try/except, so one bad row meant nobody in the cohort got mail."""
    legacy = {**_good("legacy@example.com"), "onboarding": "completed"}
    collection.find = MagicMock(
        return_value=_Cursor([_good("a@example.com"), legacy, _good("b@example.com")])
    )

    async with captured_wide_event() as wide:
        found = await read(repo)

    assert [user.email for user in found] == ["a@example.com", "b@example.com"]
    (warning,) = wide["warnings"]
    assert warning["collection"] == "users"
    assert warning["document_id"] == legacy["_id"]


class TestActivityQueries:
    @pytest.fixture(autouse=True)
    def _frozen_at_now(self) -> Iterator[None]:
        with time_machine.travel(NOW, tick=False):
            yield

    async def test_a_dormant_query_also_matches_a_user_with_neither_date(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        collection.find = MagicMock(return_value=_Cursor([]))

        await repo.find_by_activity_status(ActivityStatus.DORMANT)

        window = {"$lte": NOW - DORMANT_AFTER}
        collection.find.assert_called_once_with(
            {
                "$or": [
                    {"last_active_at": window},
                    {"last_active_at": None, "created_at": window},
                    {"last_active_at": None, "created_at": None},
                ],
                "is_active": {"$ne": False},
            }
        )

    async def test_an_among_filter_matches_no_one_for_owners_that_are_not_user_ids(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        """A template or system todo owner raised InvalidId and failed the whole maintenance sweep."""
        collection.find = MagicMock(return_value=_Cursor([]))

        await repo.find_by_activity_status(ActivityStatus.DORMANT, among=[USER_ID, "system"])

        assert collection.find.call_args.args[0]["_id"] == {"$in": [ObjectId(USER_ID), "system"]}

    async def test_an_active_query_never_matches_a_user_with_neither_date(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        collection.find = MagicMock(return_value=_Cursor([]))

        await repo.find_by_activity_status(ActivityStatus.ACTIVE)

        window = {"$gt": NOW - IDLE_AFTER}
        collection.find.assert_called_once_with(
            {
                "$or": [
                    {"last_active_at": window},
                    {"last_active_at": None, "created_at": window},
                ],
                "is_active": {"$ne": False},
            }
        )

    async def test_backfill_candidates_are_active_pre_launch_and_not_yet_backfilled(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        collection.count_documents = AsyncMock(return_value=0)

        await repo.count_backfill_candidates(NOW)

        window = {"$gt": NOW - IDLE_AFTER}
        collection.count_documents.assert_awaited_once_with(
            {
                "$or": [
                    {"last_active_at": window},
                    {"last_active_at": None, "created_at": window},
                ],
                "_id": {"$lt": ObjectId.from_datetime(NOW)},
                "memory_backfilled": {"$exists": False},
            }
        )

    async def test_activity_dates_read_only_the_two_dates(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        collection.find_one = AsyncMock(return_value={"created_at": NOW})

        dates = await repo.get_activity_dates(USER_ID)

        collection.find_one.assert_awaited_once_with(
            {"_id": ObjectId(USER_ID)}, {"last_active_at": 1, "created_at": 1}
        )
        assert dates == UserActivityDates(created_at=NOW)


class TestRecordOnboardingStep:
    """The stamp is the once-per-run gate for every onboarding step event; only its filter makes a replay a no-op."""

    async def test_stamps_the_step_only_where_it_is_not_stamped_yet(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        collection.find_one_and_update = AsyncMock(return_value=_raw())

        first = await repo.record_onboarding_step(USER_ID, OnboardingStep.PAYWALL_REACHED, NOW)

        filter_, update, kwargs = _update_call(collection)
        assert first is True
        assert filter_ == {
            "_id": ObjectId(USER_ID),
            "onboarding.steps_reached.paywall_reached": {"$exists": False},
        }
        assert update["$set"]["onboarding.steps_reached.paywall_reached"] == NOW
        assert kwargs["return_document"] is ReturnDocument.BEFORE

    async def test_an_already_stamped_step_reports_false(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        assert not await repo.record_onboarding_step(USER_ID, OnboardingStep.STARTED, NOW)


async def test_the_drafted_jobs_write_evicts_the_global_user_cache() -> None:
    """The paywall reads the user right after the Q2 save; a narrower eviction would serve the record without the jobs."""
    repo = UserRepository()
    jobs = StartingJobs(answers_fingerprint="f" * 16, chips=["Find investors"])
    user_id = str(ObjectId())
    with patch.object(repo, "_apply_raw_update", new=AsyncMock(return_value=None)) as raw:
        await repo.set_starting_jobs(user_id, jobs)

    raw.assert_awaited_once_with(
        {"_id": ObjectId(user_id)},
        {"$set": {"onboarding.starting_jobs": jobs.model_dump()}},
    )


async def test_the_quiet_hours_write_sets_them_and_returns_the_updated_user() -> None:
    repo = UserRepository()
    hours = QuietHours(enabled=False, start_hour=23, end_hour=6)
    stored = UserDocument(id=USER_ID, quiet_hours=hours)
    with patch.object(repo, "_apply_raw_update", new=AsyncMock(return_value=stored)) as raw:
        assert await repo.set_quiet_hours(USER_ID, hours) is stored

    raw.assert_awaited_once_with(
        {"_id": ObjectId(USER_ID)},
        {"$set": {"quiet_hours": {"enabled": False, "start_hour": 23, "end_hour": 6}}},
    )


class TestFindByEmailIgnoringCase:
    async def test_it_matches_the_whole_address_case_insensitively_with_metacharacters_escaped(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        collection.find = MagicMock(return_value=_Cursor([_good("Erase.Me@Example.com")]))

        found = await repo.find_by_email_ignoring_case("erase.me+1@example.com")

        # The legacy mixed-case row is found; UserDocument reads its address canonically.
        assert [user.email for user in found] == ["erase.me@example.com"]
        assert collection.find.call_args.args[0] == {
            "email": {"$regex": r"^erase\.me\+1@example\.com$", "$options": "i"}
        }


def test_a_user_id_was_minted_at_the_time_its_object_id_carries() -> None:
    assert UserRepository().id_created_at("507f1f77bcf86cd799439011") == datetime(
        2012, 10, 17, 21, 13, 27, tzinfo=UTC
    )


class TestEmailLookupsAreCanonical:
    async def test_get_by_email_looks_up_the_lowercase_address(
        self, repo: UserRepository, collection: MagicMock
    ) -> None:
        collection.find_one = AsyncMock(return_value=_good("idp@example.com"))

        found = await repo.get_by_email(" IdP@Example.com ")

        assert found is not None
        assert collection.find_one.call_args.args[0] == {"email": "idp@example.com"}

    def test_a_user_document_stores_its_address_lowercase(self) -> None:
        assert UserDocument(email="New.User@Example.com").email == "new.user@example.com"


class TestStandingPermissions:
    async def test_adding_pushes_one_permission_without_touching_the_others(self) -> None:
        repo = UserRepository()
        permission = hil_models.StandingPermission(
            id="sp_1",
            scope=hil_constants.PermissionScope.APP,
            integration="gmail",
            grant="never ask me for gmail",
        )
        appended = UserDocument(id=USER_ID)
        with patch.object(repo, "_apply_raw_update", new=AsyncMock(return_value=appended)) as raw:
            held = await repo.add_standing_permission(USER_ID, permission)

        assert held == permission
        raw.assert_awaited_once_with(
            {"_id": ObjectId(USER_ID)},
            {"$push": {"hil_preferences.standing_permissions": permission.model_dump(mode="json")}},
            extra_filter={
                "hil_preferences.standing_permissions": {
                    "$not": {
                        "$elemMatch": {
                            "scope": "app",
                            "todo_id": None,
                            "integration": "gmail",
                            "tool": None,
                        }
                    }
                }
            },
            return_document=False,
        )

    @pytest.mark.regression
    async def test_a_grant_reaching_where_one_is_held_keeps_one_in_the_newest_words(self) -> None:
        """Regression: two identical grants in one turn stored two, and revoking one left the other."""
        repo = UserRepository()
        held = hil_models.StandingPermission(
            id="sp_1",
            scope=hil_constants.PermissionScope.APP,
            integration="gmail",
            grant="never ask me for gmail",
        )
        again = held.model_copy(update={"id": "sp_2", "grant": "stop asking about gmail"})
        reworded = held.model_copy(update={"grant": again.grant})
        after = UserDocument(
            id=USER_ID,
            hil_preferences={"standing_permissions": [reworded.model_dump(mode="json")]},
        )
        raw = AsyncMock(side_effect=[None, after])
        with patch.object(repo, "_apply_raw_update", new=raw):
            assert await repo.add_standing_permission(USER_ID, again) == reworded

        assert raw.await_args_list[1].args == (
            {"_id": ObjectId(USER_ID)},
            {"$set": {"hil_preferences.standing_permissions.$[same].grant": again.grant}},
        )
        assert raw.await_args_list[1].kwargs == {
            "array_filters": [
                {
                    "same.scope": "app",
                    "same.todo_id": None,
                    "same.integration": "gmail",
                    "same.tool": None,
                }
            ]
        }

    async def test_a_grant_whose_match_was_revoked_meanwhile_says_so(self) -> None:
        repo = UserRepository()
        permission = hil_models.StandingPermission(
            id="sp_1",
            scope=hil_constants.PermissionScope.APP,
            integration="gmail",
            grant="never ask me for gmail",
        )
        without = UserDocument(id=USER_ID, hil_preferences={"standing_permissions": []})
        with (
            patch.object(repo, "_apply_raw_update", new=AsyncMock(side_effect=[None, without])),
            pytest.raises(AppError) as raised,
        ):
            await repo.add_standing_permission(USER_ID, permission)

        assert (raised.value.message, raised.value.fix, raised.value.status_code) == (
            "That permission was removed while it was being saved",
            "Ask the user to confirm it again if they still want it",
            409,
        )

    async def test_a_grant_for_no_user_fails_loud(self) -> None:
        repo = UserRepository()
        permission = hil_models.StandingPermission(
            id="sp_1",
            scope=hil_constants.PermissionScope.APP,
            integration="gmail",
            grant="never ask me for gmail",
        )
        with (
            patch.object(repo, "_apply_raw_update", new=AsyncMock(return_value=None)),
            pytest.raises(LookupError, match=f"^no user {USER_ID} to hold a standing permission$"),
        ):
            await repo.add_standing_permission(USER_ID, permission)

    async def test_removing_pulls_by_id_and_returns_the_permission_it_removed(self) -> None:
        held = hil_models.StandingPermission(
            id="sp_1",
            scope=hil_constants.PermissionScope.APP,
            integration="gmail",
            grant="never ask me for gmail",
        )
        other = held.model_copy(update={"id": "sp_2"})
        before = UserDocument(
            id=USER_ID,
            hil_preferences={
                "standing_permissions": [
                    other.model_dump(mode="json"),
                    held.model_dump(mode="json"),
                ]
            },
        )
        repo = UserRepository()
        with patch.object(repo, "_apply_raw_update", new=AsyncMock(return_value=before)) as raw:
            assert await repo.remove_standing_permission(USER_ID, "sp_1") == held

        raw.assert_awaited_once_with(
            {"_id": ObjectId(USER_ID)},
            {"$pull": {"hil_preferences.standing_permissions": {"id": "sp_1"}}},
            extra_filter={"hil_preferences.standing_permissions.id": "sp_1"},
            return_document=False,
        )

    async def test_removing_one_the_user_never_had_returns_none(self) -> None:
        repo = UserRepository()
        with patch.object(repo, "_apply_raw_update", new=AsyncMock(return_value=None)):
            assert await repo.remove_standing_permission(USER_ID, "sp_9") is None
