"""UserRepository on real Postgres and Redis.

A global cached repository over users and its onboarding, onboarding-step and platform-link
tables. These tests exercise its reads, the cache freshness guarantee (a repository write is
never shadowed by a stale cached read), the cache-exempt activity write and the activity-status
cohorts, the gated onboarding writes, and the platform and background-job named methods.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
import re

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import ensure_postgres_conversation

from app.config.feature_flags import FeatureFlag
from app.constants.email import SignupDelivery
from app.constants.hil import PermissionScope
from app.constants.user_activity import DORMANT_AFTER, IDLE_AFTER, ActivityStatus
from app.db.repositories import users as users_module
from app.db.repositories.cache import read_generation
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.repositories.users import UserRepository
from app.models.first_steps_models import FirstStepsState
from app.models.hil_models import HILPreferences, StandingPermission
from app.models.nurture_models import NurtureState
from app.models.onboarding_models import (
    PersistedTriageSummary,
    SocialProfile,
    WritingStyleExampleBlocks,
)
from app.models.quiet_hours_models import QuietHours
from app.models.user_activity_models import UserActivityDates, UserActivityRow
from app.models.user_models import (
    BioStatus,
    OnboardingPhase,
    OnboardingPreferences,
    OnboardingSubdocument,
    PersonalizationBundle,
    StartingJobs,
    UserDocument,
    UserHours,
    UserUpdate,
)
from shared.py.ids import new_object_id, object_id_floor

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
def repo() -> UserRepository:
    return UserRepository()


async def _sql(engine: AsyncEngine, statement: str, **params: object) -> list[tuple[object, ...]]:
    """Run raw SQL the way a write behind the repository's back would, triggers off for backdating."""
    async with engine.begin() as connection:
        await connection.execute(text("SET LOCAL session_replication_role = replica"))
        result = await connection.execute(text(statement), params)
        return [tuple(row) for row in result.fetchall()] if result.returns_rows else []


@pytest.fixture
def new_user() -> Callable[..., UserDocument]:
    def _make(**overrides: object) -> UserDocument:
        email = f"{new_object_id()}@b.com"
        return UserDocument.model_validate({"email": email, "name": "A", **overrides})

    return _make


class TestUserReads:
    async def test_get_by_id_and_email_roundtrip(self, repo, new_user):
        created = await repo.create(new_user(email="x@y.com"))
        assert await repo.get(created.id) == created
        assert await repo.get_by_email("x@y.com") == created
        assert await repo.get_by_email("missing@y.com") is None

    async def test_find_by_ids_skips_invalid(self, repo, new_user):
        a = await repo.create(new_user(email="c1@b.com"))
        b = await repo.create(new_user(email="c2@b.com"))
        found = await repo.find_by_ids([a.id, b.id, "not-an-objectid", "0" * 24])
        assert {u.id for u in found} == {a.id, b.id}
        assert await repo.find_by_ids([]) == []


class TestDerivedNameCleanup:
    async def test_the_scan_returns_only_users_with_a_name(self, repo, new_user):
        named = await repo.create(new_user(email="n@b.com", name="Ann"))
        await repo.create(new_user(email="blank@b.com", name=""))
        await repo.create(new_user(email="none@b.com", name=None))

        assert [user.id for user in await repo.find_named_with_email()] == [named.id]

    async def test_clearing_unsets_the_name_and_the_cached_read_sees_it(self, repo, new_user):
        created = await repo.create(new_user(email="ann.lee@b.com", name="Ann Lee"))
        await repo.get_by_email("ann.lee@b.com")

        assert await repo.clear_name_if_unchanged(created.id, "Ann Lee") is True
        assert (await repo.get(created.id)).name is None
        assert (await repo.get_by_email("ann.lee@b.com")).name is None

    async def test_a_name_changed_since_the_scan_is_not_cleared(self, repo, new_user):
        created = await repo.create(new_user(email="ann.lee@b.com", name="Annie"))

        assert await repo.clear_name_if_unchanged(created.id, "Ann Lee") is False
        assert (await repo.get(created.id)).name == "Annie"


class TestEmailIsCaseInsensitive:
    """An address is one account in any case: stored lowercase, looked up lowercase."""

    async def test_create_stores_the_lowercase_address(self, repo, new_user, pg_engine):
        await repo.create(new_user(email="Mixed.Case@Y.com"))

        assert await _sql(pg_engine, "SELECT email FROM users") == [("mixed.case@y.com",)]

    async def test_get_by_email_ignores_the_callers_case(self, repo, new_user):
        created = await repo.create(new_user(email="idp@y.com"))

        assert await repo.get_by_email("IdP@Y.com") == created


class TestCacheFreshness:
    """A cached user read must never shadow a write — a stale user is stale auth."""

    async def test_typed_update_refreshes_entity_and_query_caches(self, repo, new_user):
        created = await repo.create(new_user(email="fresh@y.com", name="Old"))
        # Warm both the entity cache (get) and the query cache (get_by_email).
        assert (await repo.get(created.id)).name == "Old"
        assert (await repo.get_by_email("fresh@y.com")).name == "Old"
        await repo.update(created.id, UserUpdate(name="New"))
        assert (await repo.get(created.id)).name == "New"
        assert (await repo.get_by_email("fresh@y.com")).name == "New"

    async def test_named_write_busts_both_caches(self, repo, new_user):
        created = await repo.create(new_user(email="raw@y.com"))
        assert (await repo.get(created.id)).selected_voice_id is None
        assert (await repo.get_by_email("raw@y.com")).selected_voice_id is None
        await repo.set_selected_voice(created.id, "voice-x")
        assert (await repo.get(created.id)).selected_voice_id == "voice-x"
        assert (await repo.get_by_email("raw@y.com")).selected_voice_id == "voice-x"

    async def test_delete_busts_both_caches(self, repo, new_user):
        created = await repo.create(new_user(email="gone@y.com"))
        await repo.get(created.id)
        await repo.get_by_email("gone@y.com")
        assert await repo.delete(created.id)
        assert await repo.get(created.id) is None
        assert await repo.get_by_email("gone@y.com") is None

    async def test_one_users_write_leaves_anothers_cached_record_alone(
        self, repo, new_user, pg_engine
    ):
        writer = await repo.create(new_user(email="writer@y.com", name="Writer"))
        bystander = await repo.create(new_user(email="bystander@y.com", name="Bystander"))
        await repo.get(writer.id)
        await repo.get(bystander.id)
        await _sql(pg_engine, "UPDATE users SET name = 'written-behind-the-repo'")

        await repo.update(writer.id, UserUpdate(name="Renamed"))

        assert (await repo.get(writer.id)).name == "Renamed"
        assert (await repo.get(bystander.id)).name == "Bystander"

    async def test_set_last_active_does_not_bump_the_generation(self, repo, new_user):
        # The one cache-exempt write: it fires on every active minute, so
        # bumping here would invalidate the whole cache that often.
        created = await repo.create(new_user(email="hot@y.com"))
        before = await read_generation(repo.cache_policy, "global")
        await repo.set_last_active(created.id, datetime.now(UTC))
        assert await read_generation(repo.cache_policy, "global") == before


def _days_ago(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


class TestActivity:
    async def test_activity_dates_skip_a_stale_cached_user(self, repo, new_user):
        """set_last_active never refreshes the cache, so activity must be read from Postgres."""
        created = await repo.create(new_user(email="c@d.com", created_at=_days_ago(90)))
        await repo.get(created.id)  # caches the user with no last_active_at
        seen = datetime.now(UTC)
        await repo.set_last_active(created.id, seen)

        dates = await repo.get_activity_dates(created.id)
        assert dates is not None
        assert dates.status(datetime.now(UTC)) is ActivityStatus.ACTIVE

    async def test_activity_dates_of_no_user_is_none(self, repo):
        assert await repo.get_activity_dates("507f1f77bcf86cd799439011") is None

    async def test_each_status_is_its_own_window(self, repo, new_user):
        active = await repo.create(new_user(last_active_at=_days_ago(1)))
        idle = await repo.create(new_user(last_active_at=_days_ago(10)))
        dormant = await repo.create(new_user(last_active_at=_days_ago(45)))

        for status, expected in (
            (ActivityStatus.ACTIVE, active),
            (ActivityStatus.IDLE, idle),
            (ActivityStatus.DORMANT, dormant),
        ):
            found = await repo.find_by_activity_status(status)
            assert [u.id for u in found] == [expected.id], status

    async def test_a_user_never_seen_is_judged_from_signup(self, repo, new_user):
        """Regression: a missing last_active_at matched no $lt, so a never-seen user was never nudged."""
        fresh = await repo.create(new_user(created_at=_days_ago(2)))
        lapsed = await repo.create(new_user(created_at=_days_ago(12)))
        gone = await repo.create(new_user(created_at=_days_ago(60)))

        assert [u.id for u in await repo.find_by_activity_status(ActivityStatus.ACTIVE)] == [
            fresh.id
        ]
        assert [u.id for u in await repo.find_by_activity_status(ActivityStatus.IDLE)] == [
            lapsed.id
        ]
        assert [u.id for u in await repo.find_by_activity_status(ActivityStatus.DORMANT)] == [
            gone.id
        ]

    async def test_last_active_wins_over_an_old_signup(self, repo, new_user):
        back = await repo.create(new_user(created_at=_days_ago(400), last_active_at=_days_ago(1)))
        assert [u.id for u in await repo.find_by_activity_status(ActivityStatus.ACTIVE)] == [
            back.id
        ]
        assert await repo.find_by_activity_status(ActivityStatus.DORMANT) == []

    async def test_among_narrows_the_cohort_to_the_given_ids(self, repo, new_user):
        mine = await repo.create(new_user(last_active_at=_days_ago(45)))
        await repo.create(new_user(last_active_at=_days_ago(45)))
        found = await repo.find_by_activity_status(ActivityStatus.DORMANT, among={mine.id})
        assert [u.id for u in found] == [mine.id]

    async def test_activity_rows_carry_the_id_and_last_seen_of_the_given_ids_only(
        self, repo, new_user
    ):
        mine = await repo.create(new_user(last_active_at=_days_ago(45)))
        await repo.create(new_user(last_active_at=_days_ago(45)))
        stored = await repo.get(mine.id)

        rows = await repo.find_activity_rows(ActivityStatus.DORMANT, among={mine.id})

        assert rows == [UserActivityRow(id=mine.id, last_active_at=stored.last_active_at)]


class TestOnboardingWrites:
    async def test_complete_onboarding_is_gated_and_idempotent(self, repo, new_user):
        created = await repo.create(new_user())
        first = await repo.complete_onboarding(
            created.id,
            phase=OnboardingPhase.COMPLETED,
            bio_status=BioStatus.COMPLETED,
            preferences=OnboardingPreferences(profession="eng"),
        )
        assert first is not None
        assert first.onboarding is not None
        assert first.onboarding.completed is True
        assert first.onboarding.phase == OnboardingPhase.COMPLETED
        # Gate misses on replay (onboarding already exists) → None, original untouched.
        second = await repo.complete_onboarding(
            created.id,
            phase=OnboardingPhase.INITIAL,
            bio_status=BioStatus.PENDING,
            preferences=OnboardingPreferences(),
        )
        assert second is None
        assert (await repo.get(created.id)).onboarding.phase == OnboardingPhase.COMPLETED

    async def test_complete_onboarding_without_timezone_keeps_the_stored_one(
        self, repo, new_user, pg_engine
    ):
        """Omitting the argument must not clear a timezone detected earlier."""
        created = await repo.create(new_user(email="tzkeep@y.com", timezone="Asia/Kolkata"))
        completed = await repo.complete_onboarding(
            created.id,
            phase=OnboardingPhase.COMPLETED,
            bio_status=BioStatus.COMPLETED,
            preferences=OnboardingPreferences(profession="eng"),
        )
        assert completed is not None
        assert completed.timezone == "Asia/Kolkata"
        assert await _sql(pg_engine, "SELECT timezone FROM users") == [("Asia/Kolkata",)]

    async def test_complete_onboarding_keeps_preferences_the_wizard_stored_earlier(
        self, repo, new_user
    ):
        """The browser language saved with the Q1/Q2 answers must survive completion."""
        created = await repo.create(new_user(email="lang@y.com"))
        await repo.update_onboarding_preferences(
            created.id, OnboardingPreferences(profession="eng", language="de-DE")
        )
        completed = await repo.complete_onboarding(
            created.id,
            phase=OnboardingPhase.COMPLETED,
            bio_status=BioStatus.PENDING,
            preferences=OnboardingPreferences(profession="founder", response_style="casual"),
        )
        assert completed is not None
        assert completed.onboarding is not None
        stored = completed.onboarding.preferences
        assert stored is not None
        assert (stored.language, stored.profession) == ("de", "founder")

    async def test_drafted_jobs_are_stored_on_the_onboarding_record_and_survive_completion(
        self, repo, new_user
    ):
        """The paywall reads them before completion and the first chat after it, with no TTL."""
        created = await repo.create(new_user(email="jobs@y.com"))
        jobs = StartingJobs(answers_fingerprint="f" * 16, chips=["Find investors", "Hire someone"])
        await repo.set_starting_jobs(created.id, jobs)
        await repo.complete_onboarding(
            created.id,
            phase=OnboardingPhase.COMPLETED,
            bio_status=BioStatus.PENDING,
            preferences=OnboardingPreferences(profession="founder"),
        )

        stored = await repo.get(created.id)
        assert stored is not None and stored.onboarding is not None
        assert stored.onboarding.starting_jobs == jobs

    async def test_update_preferences_patches_only_given_keys(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.complete_onboarding(
            created.id,
            phase=OnboardingPhase.INITIAL,
            bio_status=BioStatus.PENDING,
            preferences=OnboardingPreferences(profession="eng", response_style="brief"),
        )
        # Only `profession` is set, so exclude_unset must leave response_style alone.
        updated = await repo.update_onboarding_preferences(
            created.id, OnboardingPreferences(profession="designer")
        )
        assert updated is not None
        assert updated.onboarding is not None
        prefs = updated.onboarding.preferences
        assert prefs is not None
        assert prefs.profession == "designer"
        assert prefs.response_style == "brief"

    async def test_save_personalization_writes_bundle_and_phase(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.save_personalization(
            created.id,
            PersonalizationBundle(
                house="frostpeak",
                personality_phrase="Creative",
                user_bio="Bio",
                bio_status=BioStatus.COMPLETED,
                overlay_color="#ff0000",
                overlay_opacity=80,
            ),
        )
        onboarding = (await repo.get(created.id)).onboarding
        assert onboarding is not None
        assert onboarding.house == "frostpeak"
        assert onboarding.phase == OnboardingPhase.PERSONALIZATION_COMPLETE

    async def test_mark_gmail_personalization_done_stamps_marker_and_conversation(
        self, repo, new_user, pg_engine
    ):
        created = await repo.create(new_user())
        await ensure_postgres_conversation(pg_engine, "conv-1", created.id)
        await repo.mark_gmail_personalization_done(created.id, conversation_id="conv-1")

        onboarding = (await repo.get(created.id)).onboarding
        assert onboarding is not None
        assert isinstance(onboarding.gmail_personalization_at, datetime)
        assert onboarding.holo_conversation_id == "conv-1"

    async def test_mark_gmail_personalization_done_omits_missing_conversation(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.mark_gmail_personalization_done(created.id)

        onboarding = (await repo.get(created.id)).onboarding
        assert onboarding is not None
        assert onboarding.gmail_personalization_at is not None
        assert onboarding.holo_conversation_id is None

    async def test_set_social_profiles_overwrites(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.set_social_profiles(created.id, [SocialProfile(platform="x", url="u/x")])
        await repo.set_social_profiles(
            created.id,
            [SocialProfile(platform="y", url="u/y"), SocialProfile(platform="z", url="u/z")],
        )
        assert len((await repo.get(created.id)).onboarding.social_profiles) == 2

    async def test_set_bio_status(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.set_bio_status(created.id, BioStatus.PROCESSING)
        assert (await repo.get(created.id)).onboarding.bio_status == BioStatus.PROCESSING

    async def test_set_writing_style_user_summary(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.set_writing_style_user_summary(created.id, "my style")
        style = (await repo.get(created.id)).onboarding.writing_style
        assert style is not None
        assert style["user_edited_summary"] == "my style"

    async def test_reset_onboarding_removes_subdocument(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.complete_onboarding(
            created.id,
            phase=OnboardingPhase.INITIAL,
            bio_status=BioStatus.PENDING,
            preferences=OnboardingPreferences(),
        )
        await repo.reset_onboarding(created.id)
        assert (await repo.get(created.id)).onboarding is None

    async def test_social_profiles_written_once_then_guarded(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.set_social_profiles_if_unset(
            created.id, [SocialProfile(platform="x", url="u/x")]
        )
        first = (await repo.get(created.id)).onboarding.social_profiles
        assert len(first) == 1
        await repo.set_social_profiles_if_unset(
            created.id,
            [SocialProfile(platform="y", url="u/y"), SocialProfile(platform="z", url="u/z")],
        )
        assert (await repo.get(created.id)).onboarding.social_profiles == first


class TestSettingsWrites:
    async def test_set_channel_preferences_patches_only_given_channels(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.set_channel_preferences(created.id, {"telegram": True, "slack": False})
        prefs = (await repo.get(created.id)).notification_channel_prefs
        assert prefs == {"telegram": True, "slack": False}
        # A second call leaves unspecified channels untouched and updates given ones.
        await repo.set_channel_preferences(created.id, {"telegram": False, "discord": True})
        prefs = (await repo.get(created.id)).notification_channel_prefs
        assert prefs == {"telegram": False, "slack": False, "discord": True}

    async def test_set_channel_preferences_no_channels_is_noop(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.set_channel_preferences(created.id, {})
        assert (await repo.get(created.id)).notification_channel_prefs is None

    async def test_set_channel_preferences_rejects_an_unknown_channel(self, repo, new_user):
        created = await repo.create(new_user())
        with pytest.raises(ValueError, match="carrier-pigeon"):
            await repo.set_channel_preferences(created.id, {"carrier-pigeon": True})
        assert (await repo.get(created.id)).notification_channel_prefs is None

    async def test_mark_email_processing_complete(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.mark_email_processing_complete(created.id, 42)
        stored = await repo.get(created.id)
        assert stored.email_memory_processed is True
        assert stored.email_memory_count == 42
        assert stored.email_memory_processed_at is not None

    async def test_set_gmail_scan_timestamp(self, repo, new_user):
        created = await repo.create(new_user())
        ts = datetime(2025, 1, 1, tzinfo=UTC)
        await repo.set_gmail_scan_timestamp(created.id, ts)
        assert (await repo.get(created.id)).gmail_scanned_at == ts

    async def test_set_selected_and_starred_voices(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.set_selected_voice(created.id, "voice-1")
        await repo.set_starred_voices(created.id, ["voice-1", "voice-2"])
        stored = await repo.get(created.id)
        assert stored.selected_voice_id == "voice-1"
        assert stored.starred_voice_ids == ["voice-1", "voice-2"]

    async def test_set_holo_card_colors_and_missing_user(self, repo, new_user):
        created = await repo.create(new_user())
        assert await repo.set_holo_card_colors(created.id, "rgba(1,2,3,1)", 55)
        onboarding = (await repo.get(created.id)).onboarding
        assert onboarding is not None
        assert onboarding.overlay_color == "rgba(1,2,3,1)"
        assert onboarding.overlay_opacity == 55
        assert await repo.set_holo_card_colors("0" * 24, "x", 1) is False

    async def test_set_quiet_hours_stores_them_and_misses_an_unknown_user(self, repo, new_user):
        created = await repo.create(new_user())
        hours = QuietHours(enabled=False, start_hour=23, end_hour=6)

        updated = await repo.set_quiet_hours(created.id, hours)

        assert updated is not None
        assert updated.quiet_hours == hours
        assert (await repo.get(created.id)).quiet_hours == hours
        assert await repo.set_quiet_hours("0" * 24, hours) is None

    async def test_set_feature_flag_merges_overwrites_and_busts_the_cache(self, repo, new_user):
        created = await repo.create(new_user())
        assert (await repo.get(created.id)).feature_flags is None
        assert await repo.set_feature_flag(created.id, FeatureFlag.CODE_MODE, False)
        assert await repo.set_feature_flag(created.id, FeatureFlag.AGENT_LAB, True)
        assert (await repo.get(created.id)).feature_flags == {
            FeatureFlag.CODE_MODE: False,
            FeatureFlag.AGENT_LAB: True,
        }
        await repo.set_feature_flag(created.id, FeatureFlag.AGENT_LAB, False)
        assert (await repo.get(created.id)).feature_flags == {
            FeatureFlag.CODE_MODE: False,
            FeatureFlag.AGENT_LAB: False,
        }
        assert await repo.set_feature_flag("0" * 24, FeatureFlag.AGENT_LAB, True) is False


class TestUserCounts:
    async def test_list_all_ids(self, repo, new_user):
        a = await repo.create(new_user(email="a1@b.com"))
        b = await repo.create(new_user(email="a2@b.com"))
        assert set(await repo.list_all_ids()) == {a.id, b.id}

    async def test_get_hours_reads_the_timezone_and_quiet_hours_alone(self, repo, new_user):
        hours = QuietHours(enabled=True, start_hour=23, end_hour=6)
        created = await repo.create(new_user(timezone="Asia/Kolkata", quiet_hours=hours))

        assert await repo.get_hours(created.id) == UserHours(
            timezone="Asia/Kolkata", quiet_hours=hours
        )
        assert await repo.get_hours("0" * 24) is None

    async def test_count_created_before(self, repo, new_user):
        cutoff = datetime(2025, 6, 1, tzinfo=UTC)
        await repo.create(new_user(created_at=datetime(2025, 1, 1, tzinfo=UTC)))
        await repo.create(new_user(created_at=datetime(2025, 3, 1, tzinfo=UTC)))
        await repo.create(new_user(created_at=datetime(2025, 12, 1, tzinfo=UTC)))
        assert await repo.count_created_before(cutoff) == 2


class TestWorkerScans:
    async def test_find_stuck_personalization(self, repo, new_user, pg_engine):
        cutoff = datetime.now(UTC) - timedelta(minutes=30)
        old = datetime.now(UTC) - timedelta(hours=1)

        async def at_phase(phase: OnboardingPhase) -> UserDocument:
            created = await repo.create(new_user())
            await repo.complete_onboarding(
                created.id,
                phase=phase,
                bio_status=BioStatus.PENDING,
                preferences=OnboardingPreferences(),
            )
            return created

        # Stuck: pending, its onboarding untouched since before the cutoff.
        stuck = await at_phase(OnboardingPhase.PERSONALIZATION_PENDING)
        await _sql(
            pg_engine,
            "UPDATE user_onboarding SET updated_at = :old WHERE user_id = :id",
            old=old,
            id=stuck.id,
        )
        # Not stuck: pending but freshly written.
        await at_phase(OnboardingPhase.PERSONALIZATION_PENDING)
        # Not stuck: a different phase.
        await at_phase(OnboardingPhase.COMPLETED)

        found = await repo.find_stuck_personalization(cutoff, limit=50)

        assert [u.id for u in found] == [stuck.id]

    async def test_record_inactive_email(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.record_inactive_email(created.id, 2)
        stored = await repo.get(created.id)
        assert stored.inactive_email_count == 2
        assert stored.last_inactive_email_sent is not None

    async def test_backfill_candidates_by_activity_creation_and_marker(self, repo, new_user):
        # Eligible: active, created before cutoff (a fresh id is minted now, so the
        # cutoff is tomorrow).
        eligible = await repo.create(new_user(last_active_at=datetime.now(UTC)))
        # Excluded: already backfilled.
        await repo.create(
            new_user(last_active_at=datetime.now(UTC), memory_backfilled=datetime.now(UTC))
        )
        # Excluded: idle, not active.
        await repo.create(new_user(last_active_at=_days_ago(10)))
        future = datetime.now(UTC) + timedelta(days=1)
        assert await repo.count_backfill_candidates(future) == 1
        ids = await repo.find_backfill_candidate_ids(future, limit=10)
        assert ids == [eligible.id]

    async def test_mark_memory_backfilled_stamps_an_utc_instant(
        self, repo, new_user, local_time_offset_from_utc
    ):
        """The marker is compared against a UTC cutoff by the daily cron, so a naive local now() would re-select or hide the user."""
        created = await repo.create(new_user())
        before = datetime.now(UTC)
        await repo.mark_memory_backfilled(created.id)
        stamped = (await repo.get(created.id)).memory_backfilled
        assert stamped is not None
        assert before <= stamped <= datetime.now(UTC)


class TestSignupDeliveryStamps:
    """The signup-delivery recovery sweep's find/retire pair; pure query shape a stubbed repository proves nothing about."""

    @staticmethod
    def _recent(ages_in_hours: int) -> datetime:
        return datetime.now(UTC) - timedelta(hours=ages_in_hours)

    async def test_only_recent_signups_missing_a_stamp_are_selected(self, repo, new_user):
        """Missing un-stamped users loses a lost enqueue; including settled/ancient ones re-mails people, since old accounts carry no stamp at all."""
        lookback = datetime.now(UTC) - timedelta(days=7)
        settled = datetime.now(UTC)
        # Inserted oldest-first, so the natural order is the reverse of the
        # expected one: an unsorted query cannot accidentally pass this.
        owed_one = await repo.create(
            new_user(email="half@b.com", created_at=self._recent(2), welcome_email_sent_at=settled)
        )
        owed_both = await repo.create(new_user(email="owed@b.com", created_at=self._recent(1)))
        # Excluded: both deliveries already landed.
        await repo.create(
            new_user(
                email="done@b.com",
                created_at=self._recent(3),
                welcome_email_sent_at=settled,
                marketing_contact_added_at=settled,
            )
        )
        # Excluded: predates the lookback, so its missing stamps mean "before
        # this mechanism existed", not "still owed".
        await repo.create(
            new_user(email="ancient@b.com", created_at=datetime.now(UTC) - timedelta(days=8))
        )

        ids = await repo.find_undelivered_signup_ids(lookback, limit=10)

        # Newest first: a capped run should drain the freshest signups, whose
        # welcome email is still worth sending, before older ones.
        assert ids == [owed_both.id, owed_one.id]

    async def test_the_lookback_boundary_includes_the_user_sitting_on_it(self, repo, new_user):
        boundary = datetime.now(UTC) - timedelta(days=7)
        on_boundary = await repo.create(new_user(email="on@b.com", created_at=boundary))
        await repo.create(new_user(email="off@b.com", created_at=boundary - timedelta(seconds=1)))

        ids = await repo.find_undelivered_signup_ids(boundary, limit=10)

        assert ids == [on_boundary.id]

    async def test_the_batch_is_capped_and_takes_the_newest(self, repo, new_user):
        """The cap keeps one run from spiking the ESP; the stamps let the next run resume with whoever is left."""
        # Oldest inserted first. Natural order would hand back the two oldest,
        # which is exactly the batch a capped run must NOT take: the stalest
        # signups, whose welcome email is least worth sending.
        await repo.create(new_user(email="n3@b.com", created_at=self._recent(3)))
        middle = await repo.create(new_user(email="n2@b.com", created_at=self._recent(2)))
        newest = await repo.create(new_user(email="n1@b.com", created_at=self._recent(1)))

        ids = await repo.find_undelivered_signup_ids(self._recent(24), limit=2)

        assert ids == [newest.id, middle.id]

    async def test_nurture_candidates_are_recent_signups_with_email_on_paged_by_id(
        self, repo, new_user
    ):
        since = self._recent(24)
        opted_in = await repo.create(new_user(email="in@b.com", created_at=self._recent(2)))
        default = await repo.create(
            new_user(
                email="default@b.com",
                created_at=self._recent(3),
                notification_channel_prefs={"telegram": False},
            )
        )
        await repo.create(
            new_user(
                email="off@b.com",
                created_at=self._recent(2),
                notification_channel_prefs={"email": False},
            )
        )
        await repo.create(new_user(email="ancient@b.com", created_at=self._recent(48)))

        first = await repo.find_nurture_candidates(since, limit=1)
        second = await repo.find_nurture_candidates(since, limit=1, after=first[0].id)
        rest = await repo.find_nurture_candidates(since, limit=1, after=second[0].id)

        assert sorted([first[0].id, second[0].id]) == sorted([opted_in.id, default.id])
        assert first[0].id < second[0].id
        assert rest == []

    async def test_stamping_one_delivery_leaves_the_other_owed(
        self, repo, new_user, local_time_offset_from_utc
    ):
        """The two deliveries fail independently, so stamping both when only one landed would lose the other with no trace."""
        created = await repo.create(new_user(created_at=self._recent(1)))
        # Warm the entity cache first: a stamp shadowed by a stale cached read
        # would let the job re-send a delivery it had already made.
        assert (await repo.get(created.id)).welcome_email_sent_at is None
        before = datetime.now(UTC)

        assert (
            await repo.stamp_signup_deliveries(created.id, [SignupDelivery.WELCOME_EMAIL]) is True
        )

        stored = await repo.get(created.id)
        assert stored.welcome_email_sent_at is not None
        assert before <= stored.welcome_email_sent_at <= datetime.now(UTC)
        assert stored.marketing_contact_added_at is None
        # Still owed the contact, so the sweep must still find them.
        assert await repo.find_undelivered_signup_ids(self._recent(24), limit=10) == [created.id]

    async def test_stamping_both_retires_the_signup_from_the_sweep(self, repo, new_user):
        created = await repo.create(new_user(created_at=self._recent(1)))

        await repo.stamp_signup_deliveries(created.id, list(SignupDelivery))

        stored = await repo.get(created.id)
        assert stored.welcome_email_sent_at is not None
        assert stored.marketing_contact_added_at is not None
        assert await repo.find_undelivered_signup_ids(self._recent(24), limit=10) == []

    async def test_stamping_a_user_that_no_longer_exists_touches_nobody(self, repo, new_user):
        """A user deleted between the sweep's scan and the job's run: the write matches nothing and must not spill onto whoever is left."""
        survivor = await repo.create(new_user(created_at=self._recent(1)))

        # Reported, not swallowed: a stamp that matched nobody means the job
        # just delivered to a user who is already gone.
        assert await repo.stamp_signup_deliveries("0" * 24, list(SignupDelivery)) is False

        stored = await repo.get(survivor.id)
        assert stored.welcome_email_sent_at is None
        assert stored.marketing_contact_added_at is None
        assert await repo.find_undelivered_signup_ids(self._recent(24), limit=10) == [survivor.id]


class TestPlatformLinking:
    async def test_link_lookup_and_unlink(self, repo, new_user):
        created = await repo.create(new_user())
        connected_at = datetime(2026, 1, 1, tzinfo=UTC)
        linked = await repo.link_platform(
            created.id, "telegram", {"id": "tg123", "username": "u"}, connected_at
        )
        assert linked is not None
        assert linked.platform_links == {"telegram": {"id": "tg123", "username": "u"}}
        assert linked.platform_links_connected_at == {"telegram": connected_at}
        found = await repo.get_by_platform_id("telegram", "tg123")
        assert found is not None and found.id == created.id
        assert "tg123" in await repo.list_platform_user_ids("telegram", limit=10)

    async def test_platform_user_ids_page_in_order_by_cursor(self, repo, new_user):
        for platform_id in ("tg3", "tg1", "tg2"):
            created = await repo.create(new_user())
            await repo.link_platform(
                created.id, "telegram", {"id": platform_id}, datetime(2026, 1, 1, tzinfo=UTC)
            )

        first = await repo.list_platform_user_ids("telegram", limit=2)
        rest = await repo.list_platform_user_ids("telegram", limit=2, after=first[-1])

        assert (first, rest) == (["tg1", "tg2"], ["tg3"])
        unlinked = await repo.unlink_platform(created.id, "telegram")
        assert unlinked is not None and unlinked.platform_links is None
        assert await repo.get_by_platform_id("telegram", "tg123") is None

    async def test_link_missing_user_returns_none(self, repo):
        assert (
            await repo.link_platform("0" * 24, "telegram", {"id": "x"}, datetime.now(UTC)) is None
        )


class TestHilPreferenceWrites:
    """HIL preference writes, on real Postgres: each key is its own column or row, so one write never rewrites another."""

    async def test_setting_an_override_touches_only_that_tools_row(self, repo, new_user):
        user = await repo.create(new_user(hil_preferences={"mode": "always_ask"}))
        await repo.set_hil_tool_override(user.id, "other", False)

        await repo.set_hil_tool_override(user.id, "GMAIL_SEND_EMAIL", True)

        got = await repo.get(user.id)
        assert got is not None
        assert got.hil_preferences == HILPreferences(
            mode="always_ask", tool_overrides={"other": False, "GMAIL_SEND_EMAIL": True}
        )

    async def test_a_dotted_mcp_tool_name_stays_one_tool(self, repo, new_user):
        user = await repo.create(new_user())

        await repo.set_hil_tool_override(user.id, "server.action", True)

        got = await repo.get(user.id)
        assert got is not None
        assert got.hil_preferences is not None
        assert got.hil_preferences.tool_overrides == {"server.action": True}

    async def test_a_dollar_prefixed_tool_name_is_a_literal_not_an_expression(self, repo, new_user):
        user = await repo.create(new_user())

        await repo.set_hil_tool_override(user.id, "$weird_tool", True)

        got = await repo.get(user.id)
        assert got is not None
        assert got.hil_preferences is not None
        assert got.hil_preferences.tool_overrides == {"$weird_tool": True}

    async def test_false_is_a_real_setting_and_none_clears(self, repo, new_user):
        # False means "always allow this tool" — coercing it to a clear would
        # silently re-gate a tool the user disarmed.
        user = await repo.create(new_user())

        await repo.set_hil_tool_override(user.id, "t1", False)
        await repo.set_hil_tool_override(user.id, "t2", True)
        await repo.set_hil_tool_override(user.id, "t2", None)

        got = await repo.get(user.id)
        assert got is not None
        assert got.hil_preferences is not None
        assert got.hil_preferences.tool_overrides == {"t1": False}

    async def test_partial_field_updates_leave_the_other_field_alone(self, repo, new_user):
        user = await repo.create(new_user(hil_preferences={"mode": "always_ask"}))
        await repo.set_hil_tool_override(user.id, "send", True)

        await repo.set_hil_preference_fields(user.id, mode="auto")

        got = await repo.get(user.id)
        assert got is not None
        assert got.hil_preferences == HILPreferences(mode="auto", tool_overrides={"send": True})

    async def test_an_empty_override_map_clears_rather_than_being_ignored(self, repo, new_user):
        user = await repo.create(new_user(hil_preferences={"mode": "auto"}))
        await repo.set_hil_tool_override(user.id, "send", True)

        await repo.set_hil_preference_fields(user.id, tool_overrides={})

        got = await repo.get(user.id)
        assert got is not None
        assert got.hil_preferences == HILPreferences(mode="auto")

    async def test_an_override_map_replaces_the_whole_set(self, repo, new_user):
        user = await repo.create(new_user())
        await repo.set_hil_tool_override(user.id, "old", True)

        await repo.set_hil_preference_fields(user.id, tool_overrides={"new": False})

        got = await repo.get(user.id)
        assert got is not None
        assert got.hil_preferences is not None
        assert got.hil_preferences.tool_overrides == {"new": False}

    async def test_never_auto_tools_is_written_beside_the_other_fields(self, repo, new_user):
        user = await repo.create(new_user(hil_preferences={"mode": "auto"}))

        await repo.set_hil_preference_fields(user.id, never_auto_tools=["send_email"])

        got = await repo.get(user.id)
        assert got is not None
        assert got.hil_preferences == HILPreferences(mode="auto", never_auto_tools=["send_email"])

    async def test_supplying_nothing_writes_nothing(self, repo, new_user):
        user = await repo.create(new_user(hil_preferences={"mode": "auto"}))

        await repo.set_hil_preference_fields(user.id)

        got = await repo.get(user.id)
        assert got is not None
        assert got.hil_preferences == HILPreferences(mode="auto")

    async def test_a_user_who_set_nothing_has_no_preferences(self, repo, new_user):
        user = await repo.create(new_user())

        assert (await repo.get(user.id)).hil_preferences is None

    async def test_the_entity_cache_never_serves_a_pre_write_read(self, repo, new_user):
        user = await repo.create(new_user())
        assert await repo.get(user.id) is not None  # seed the entity cache

        await repo.set_hil_tool_override(user.id, "send", True)

        got = await repo.get(user.id)
        assert got is not None
        assert got.hil_preferences is not None
        assert got.hil_preferences.tool_overrides == {"send": True}


class TestSignInStamps:
    async def test_a_signup_keeps_how_and_when_the_account_first_signed_in(self, repo, new_user):
        at = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)

        created, was_created = await repo.get_or_create_by_email(
            new_user(signup_method="GoogleOAuth", last_login_at=at, last_login_method="GoogleOAuth")
        )

        assert was_created
        stored = await repo.get(created.id)
        assert stored is not None
        assert (stored.signup_method, stored.last_login_at, stored.last_login_method) == (
            "GoogleOAuth",
            at,
            "GoogleOAuth",
        )

    async def test_a_later_login_moves_the_last_two_and_never_the_signup_method(
        self, repo, new_user
    ):
        created = await repo.create(
            new_user(signup_method="GoogleOAuth", last_login_method="GoogleOAuth")
        )
        later = datetime(2026, 12, 9, 7, 0, tzinfo=UTC)

        await repo.update(
            created.id, UserUpdate(last_login_at=later, last_login_method="MagicAuth")
        )

        stored = await repo.get(created.id)
        assert stored is not None
        assert (stored.signup_method, stored.last_login_at, stored.last_login_method) == (
            "GoogleOAuth",
            later,
            "MagicAuth",
        )

    async def test_an_account_from_before_the_stamps_reads_them_as_none(self, repo, new_user):
        created = await repo.create(new_user())

        stored = await repo.get(created.id)

        assert stored is not None
        assert (stored.signup_method, stored.last_login_at, stored.last_login_method) == (
            None,
            None,
            None,
        )

    async def test_a_method_outside_the_workos_set_is_refused_by_the_table(
        self, pg_engine: AsyncEngine, repo, new_user
    ):
        created = await repo.create(new_user())

        with pytest.raises(IntegrityError, match="users_signup_method_check"):
            await _sql(
                pg_engine,
                "UPDATE users SET signup_method = 'carrier-pigeon' WHERE id = :id",
                id=created.id,
            )


_GUARD = (
    "a new user's onboarding, platform links, tool overrides, standing permissions"
    " and nurture history are written by their own methods"
)
_EDGE_NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


def _permission(permission_id: str, tool: str, granted_at: datetime) -> StandingPermission:
    return StandingPermission(
        id=permission_id,
        scope=PermissionScope.APP,
        tool=tool,
        grant=f"{tool} is fine",
        granted_at=granted_at,
    )


async def _held_back_by_a_row_share(
    engine: AsyncEngine, user_id: str, operation: Callable[[], Awaitable[object]]
) -> bool:
    """Run operation while another transaction holds a KEY SHARE on the user; True when it had to wait.

    Only the FOR UPDATE a write takes to serialise on the user conflicts with a key share.
    """
    async with engine.begin() as holder:
        await holder.execute(
            text("SELECT id FROM users WHERE id = :id FOR KEY SHARE"), {"id": user_id}
        )
        task = asyncio.ensure_future(operation())
        finished, _ = await asyncio.wait({task}, timeout=0.5)
        waited = not finished
    await task
    return waited


class TestActivityWindowEdges:
    """A window is (after, until]: an instant on an edge is in exactly one status."""

    @pytest.fixture(autouse=True)
    def _clock(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(users_module, "_now", lambda: _EDGE_NOW)

    async def test_the_instant_a_week_back_is_idle_and_not_active(self, repo, new_user):
        edge = await repo.create(new_user(last_active_at=_EDGE_NOW - IDLE_AFTER))

        assert await repo.find_by_activity_status(ActivityStatus.ACTIVE) == []
        assert [u.id for u in await repo.find_by_activity_status(ActivityStatus.IDLE)] == [edge.id]

    async def test_the_instant_a_month_back_is_dormant_and_not_idle(self, repo, new_user):
        edge = await repo.create(new_user(last_active_at=_EDGE_NOW - DORMANT_AFTER))

        assert await repo.find_by_activity_status(ActivityStatus.IDLE) == []
        assert [u.id for u in await repo.find_by_activity_status(ActivityStatus.DORMANT)] == [
            edge.id
        ]

    async def test_a_signup_on_an_edge_is_judged_the_same_way(self, repo, new_user):
        edge = await repo.create(new_user(created_at=_EDGE_NOW - IDLE_AFTER))

        assert await repo.find_by_activity_status(ActivityStatus.ACTIVE) == []
        assert [u.id for u in await repo.find_by_activity_status(ActivityStatus.IDLE)] == [edge.id]


class TestActivityDatesCarryBothInstants:
    async def test_a_user_never_seen_active_has_its_signup_instant(self, repo, new_user):
        created = await repo.create(new_user(created_at=_days_ago(3)))
        stored = await repo.get(created.id)

        assert await repo.get_activity_dates(created.id) == UserActivityDates(
            last_active_at=None, created_at=stored.created_at
        )


class TestScanBoundariesAndPages:
    async def test_the_holo_card_rank_counts_only_users_before_the_instant(self, repo, new_user):
        at = datetime(2026, 3, 1, tzinfo=UTC)
        await repo.create(new_user(created_at=at - timedelta(seconds=1)))
        await repo.create(new_user(created_at=at))

        assert await repo.count_created_before(at) == 1
        assert await repo.count_created_before(at + timedelta(seconds=1)) == 2

    async def test_stuck_personalization_is_pending_older_than_the_cutoff_in_id_order(
        self, repo, new_user, pg_engine
    ):
        cutoff = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)

        async def onboarded(phase: OnboardingPhase, updated_at: datetime) -> UserDocument:
            created = await repo.create(new_user())
            await repo.complete_onboarding(
                created.id,
                phase=phase,
                bio_status=BioStatus.PENDING,
                preferences=OnboardingPreferences(),
            )
            await _sql(
                pg_engine,
                "UPDATE user_onboarding SET updated_at = :at WHERE user_id = :id",
                at=updated_at,
                id=created.id,
            )
            return created

        old = cutoff - timedelta(hours=1)
        pending = OnboardingPhase.PERSONALIZATION_PENDING
        stuck = [await onboarded(pending, old) for _ in range(3)]
        await onboarded(OnboardingPhase.COMPLETED, old)
        await onboarded(pending, cutoff)

        found = await repo.find_stuck_personalization(cutoff, limit=2)
        unbounded = await repo.find_stuck_personalization(cutoff, limit=50)

        assert [u.id for u in found] == sorted(u.id for u in stuck)[:2]
        # the row changed exactly at the cutoff is not stuck yet, page limit aside
        assert [u.id for u in unbounded] == sorted(u.id for u in stuck)

    async def test_nurture_candidates_include_the_lookback_instant_and_fill_one_page(
        self, repo, new_user
    ):
        since = datetime(2026, 3, 1, tzinfo=UTC)
        edge = await repo.create(new_user(created_at=since))
        later = [
            await repo.create(new_user(created_at=since + timedelta(hours=1))) for _ in range(2)
        ]
        await repo.create(new_user(created_at=since - timedelta(seconds=1)))

        everyone = await repo.find_nurture_candidates(since, limit=10)
        page = await repo.find_nurture_candidates(since, limit=2)

        expected = sorted(u.id for u in [edge, *later])
        assert [u.id for u in everyone] == expected
        assert [u.id for u in page] == expected[:2]

    async def test_backfill_cutoff_excludes_the_id_minted_on_it_and_batches_by_recency(
        self, repo, new_user
    ):
        cutoff = datetime(2026, 3, 1, tzinfo=UTC)
        now = datetime.now(UTC)
        before = [
            await repo.create(
                new_user(
                    id=object_id_floor(cutoff - timedelta(days=n)),
                    last_active_at=now - timedelta(minutes=n),
                )
            )
            for n in (1, 2, 3)
        ]
        await repo.create(new_user(id=object_id_floor(cutoff), last_active_at=now))

        assert await repo.count_backfill_candidates(cutoff) == 3
        batch = await repo.find_backfill_candidate_ids(cutoff, limit=2)
        assert batch == [before[0].id, before[1].id]


class TestPlatformLinkIdentity:
    async def test_the_same_external_id_on_two_platforms_is_two_links(self, repo, new_user):
        on_telegram = await repo.create(new_user())
        on_discord = await repo.create(new_user())
        linked = datetime(2026, 1, 1, tzinfo=UTC)
        await repo.link_platform(on_telegram.id, "telegram", {"id": "42"}, linked)
        await repo.link_platform(on_discord.id, "discord", {"id": "42"}, linked)

        assert (await repo.get_by_platform_id("telegram", "42")).id == on_telegram.id
        assert (await repo.get_by_platform_id("discord", "42")).id == on_discord.id
        assert await repo.list_platform_user_ids("telegram", limit=10) == ["42"]

    async def test_a_link_keeps_its_display_name(self, repo, new_user):
        created = await repo.create(new_user())
        record = {"id": "U1", "username": "ann", "display_name": "Ann L"}

        linked = await repo.link_platform(
            created.id, "slack", record, datetime(2026, 1, 1, tzinfo=UTC)
        )

        assert linked.platform_links == {"slack": record}
        assert (await repo.get(created.id)).platform_links == {"slack": record}

    async def test_linking_a_platform_again_replaces_the_earlier_link(self, repo, new_user):
        created = await repo.create(new_user())
        first = datetime(2026, 1, 1, tzinfo=UTC)
        second = datetime(2026, 2, 1, tzinfo=UTC)
        await repo.link_platform(
            created.id, "slack", {"id": "U1", "username": "ann", "display_name": "Ann"}, first
        )

        relinked = await repo.link_platform(created.id, "slack", {"id": "U2"}, second)

        assert relinked.platform_links == {"slack": {"id": "U2"}}
        assert relinked.platform_links_connected_at == {"slack": second}
        assert await repo.get_by_platform_id("slack", "U1") is None

    async def test_unlinking_removes_only_that_users_link_on_that_platform(
        self, repo, new_user, pg_engine
    ):
        ann = await repo.create(new_user())
        bo = await repo.create(new_user())
        linked = datetime(2026, 1, 1, tzinfo=UTC)
        await repo.link_platform(ann.id, "telegram", {"id": "t-ann"}, linked)
        await repo.link_platform(ann.id, "discord", {"id": "d-ann"}, linked)
        await repo.link_platform(bo.id, "telegram", {"id": "t-bo"}, linked)

        after = await repo.unlink_platform(ann.id, "telegram")

        assert after.platform_links == {"discord": {"id": "d-ann"}}
        assert await _sql(
            pg_engine,
            "SELECT platform_user_id FROM user_platform_links WHERE user_id = :id",
            id=bo.id,
        ) == [("t-bo",)]


class TestSignupOfAnExistingAddress:
    async def test_it_returns_the_user_already_holding_the_address_uncreated(self, repo, new_user):
        first, created = await repo.get_or_create_by_email(new_user(email="dup@b.com", name="One"))
        other, _ = await repo.get_or_create_by_email(new_user(email="other@b.com"))

        again, created_again = await repo.get_or_create_by_email(
            new_user(email="DUP@b.com", name="Two")
        )

        assert (created, created_again) == (True, False)
        assert again.id == first.id != other.id
        assert again.name == "One"

    async def test_a_conflict_whose_user_cannot_be_read_is_an_error(
        self, repo, new_user, monkeypatch
    ):
        await repo.create(new_user(email="dup@b.com"))

        async def nobody(*_where: object) -> None:
            return None

        monkeypatch.setattr(repo, "_find_one", nobody)

        with pytest.raises(
            RepositoryError,
            match=re.escape("user 'dup@b.com' conflicted on insert but cannot be read"),
        ):
            await repo.get_or_create_by_email(new_user(email="dup@b.com"))


class TestANewUserCarriesNoChildRows:
    @pytest.mark.parametrize(
        "fields",
        [
            {"onboarding": OnboardingSubdocument()},
            {"platform_links": {"telegram": {"id": "t"}}},
            {"nurture": NurtureState(completed_steps=["welcome"])},
            {"hil_preferences": {"tool_overrides": {"send": True}}},
            {
                "hil_preferences": {
                    "standing_permissions": [
                        _permission("p1", "send", datetime(2026, 1, 1, tzinfo=UTC))
                    ]
                }
            },
        ],
        ids=["onboarding", "links", "nurture", "overrides", "permissions"],
    )
    async def test_each_belongs_to_its_own_method(self, repo, new_user, fields):
        with pytest.raises(ValueError, match=f"^{re.escape(_GUARD)}$"):
            await repo.create(new_user(**fields))

    async def test_first_steps_are_stored_with_the_user(self, repo, new_user):
        at = datetime(2026, 4, 1, 8, 0, tzinfo=UTC)
        steps = FirstStepsState(collapsed=True, collapsed_at=at)

        created = await repo.create(new_user(first_steps=steps))

        assert created.first_steps == steps
        assert (await repo.get(created.id)).first_steps == steps

    async def test_collapsing_the_checklist_is_read_back_as_the_state(self, repo, new_user):
        created = await repo.create(new_user())

        await repo.set_first_steps_collapsed(created.id, True)

        state = (await repo.get(created.id)).first_steps
        assert state.collapsed is True
        assert state.collapsed_at is not None

    async def test_collapsing_reports_whether_the_user_existed(self, repo, new_user):
        created = await repo.create(new_user())

        assert await repo.set_first_steps_collapsed(created.id, True) is True
        assert await repo.set_first_steps_collapsed(new_object_id(), True) is False


class TestOnboardingWriteDetails:
    async def test_an_explicit_completion_instant_is_kept_and_none_is_now(self, repo, new_user):
        at = datetime(2026, 2, 1, 9, 0, tzinfo=UTC)
        explicit = await repo.create(new_user())
        implicit = await repo.create(new_user())
        done = {"phase": OnboardingPhase.COMPLETED, "bio_status": BioStatus.PENDING}

        await repo.complete_onboarding(
            explicit.id, **done, preferences=OnboardingPreferences(), completed_at=at
        )
        before = datetime.now(UTC)
        await repo.complete_onboarding(implicit.id, **done, preferences=OnboardingPreferences())

        assert (await repo.get(explicit.id)).onboarding.completed_at == at
        stamped = (await repo.get(implicit.id)).onboarding.completed_at
        assert before <= stamped <= datetime.now(UTC)

    async def test_patching_nothing_returns_the_user_unchanged(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.complete_onboarding(
            created.id,
            phase=OnboardingPhase.COMPLETED,
            bio_status=BioStatus.PENDING,
            preferences=OnboardingPreferences(profession="Chef"),
        )

        patched = await repo.update_onboarding_preferences(created.id, OnboardingPreferences())

        assert patched == await repo.get(created.id)
        assert patched.onboarding.preferences.profession == "Chef"

    async def test_a_user_edited_summary_lands_beside_the_generated_one(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.set_writing_style_and_triage(created.id, writing_style_summary="Short and dry")

        await repo.set_writing_style_user_summary(created.id, "Warm")

        style = (await repo.get(created.id)).onboarding.writing_style
        assert style == {"summary": "Short and dry", "user_edited_summary": "Warm"}


class _StampedExample(WritingStyleExampleBlocks):
    """An example block with a field only JSON-mode dumping can store."""

    at: datetime


class _StampedTriage(PersistedTriageSummary):
    """A triage summary with a field only JSON-mode dumping can store."""

    at: datetime


class TestWritingStyleAndTriageWrites:
    async def test_an_example_lands_beside_the_summary_already_stored(self, repo, new_user):
        created = await repo.create(new_user())
        await repo.set_writing_style_and_triage(created.id, writing_style_summary="Short and dry")

        await repo.set_writing_style_and_triage(
            created.id, writing_style_example=WritingStyleExampleBlocks(greeting="Hi", body=["a"])
        )

        style = (await repo.get(created.id)).onboarding.writing_style
        assert style == {
            "summary": "Short and dry",
            "example": {"greeting": "Hi", "body": ["a"], "name": "", "signoff": ""},
        }

    async def test_a_triage_summary_is_stored_as_its_json(self, repo, new_user):
        created = await repo.create(new_user())

        await repo.set_writing_style_and_triage(
            created.id,
            triage_summary=PersistedTriageSummary(total_scanned=3, summary="Quiet", patterns=["p"]),
        )

        triage = (await repo.get(created.id)).onboarding.triage_summary
        assert triage == {
            "total_scanned": 3,
            "total_unread": 0,
            "summary": "Quiet",
            "patterns": ["p"],
            "important_emails": [],
        }

    async def test_example_and_triage_are_dumped_as_json_not_python(self, repo, new_user):
        created = await repo.create(new_user())
        at = datetime(2026, 4, 1, 8, 0, tzinfo=UTC)

        await repo.set_writing_style_and_triage(
            created.id,
            writing_style_example=_StampedExample(body=["a"], at=at),
            triage_summary=_StampedTriage(at=at),
        )

        onboarding = (await repo.get(created.id)).onboarding
        assert onboarding.writing_style["example"]["at"] == "2026-04-01T08:00:00Z"
        assert onboarding.triage_summary["at"] == "2026-04-01T08:00:00Z"


class TestAnIdClashOnSignup:
    async def test_a_clash_on_the_id_is_an_error_not_a_swallowed_conflict(self, repo, new_user):
        taken = await repo.create(new_user())

        with pytest.raises(AlreadyExistsError):
            await repo.get_or_create_by_email(new_user(id=taken.id))


class TestHilWritesDetails:
    async def test_a_new_mode_replaces_the_stored_one(self, repo, new_user):
        user = await repo.create(new_user(hil_preferences={"mode": "always_ask"}))

        await repo.set_hil_preference_fields(user.id, mode="always_allow")

        assert (await repo.get(user.id)).hil_preferences.mode == "always_allow"

    async def test_clearing_one_tool_leaves_other_tools_and_other_users_alone(
        self, repo, new_user, pg_engine
    ):
        ann = await repo.create(new_user())
        bo = await repo.create(new_user())
        for user in (ann, bo):
            await repo.set_hil_tool_override(user.id, "send", True)
        await repo.set_hil_tool_override(ann.id, "other", False)

        await repo.set_hil_tool_override(ann.id, "send", None)

        assert (await repo.get(ann.id)).hil_preferences.tool_overrides == {"other": False}
        assert await _sql(
            pg_engine, "SELECT tool_name FROM user_hil_tool_overrides WHERE user_id = :id", id=bo.id
        ) == [("send",)]

    async def test_an_override_write_takes_turns_on_the_users_row(self, repo, new_user, pg_engine):
        user = await repo.create(new_user())

        waited = await _held_back_by_a_row_share(
            pg_engine, user.id, lambda: repo.set_hil_preference_fields(user.id, mode="auto")
        )

        assert waited

    async def test_a_single_tool_override_takes_turns_on_the_users_row(
        self, repo, new_user, pg_engine
    ):
        user = await repo.create(new_user())

        waited = await _held_back_by_a_row_share(
            pg_engine, user.id, lambda: repo.set_hil_tool_override(user.id, "send", True)
        )

        assert waited

    async def test_a_nurture_step_takes_turns_on_the_users_row(self, repo, new_user, pg_engine):
        user = await repo.create(new_user())

        waited = await _held_back_by_a_row_share(
            pg_engine,
            user.id,
            lambda: repo.record_nurture_step(
                user.id, "welcome", at=datetime.now(UTC), status="sent"
            ),
        )

        assert waited


class TestStandingPermissions:
    async def test_they_read_back_oldest_grant_first_and_ties_by_id(self, repo, new_user):
        user = await repo.create(new_user())
        early, late = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC)
        for permission in (
            _permission("b", "tool-b", late),
            _permission("a", "tool-a", late),
            _permission("z", "tool-z", early),
        ):
            await repo.add_standing_permission(user.id, permission)

        stored = (await repo.get(user.id)).hil_preferences.standing_permissions

        assert [p.id for p in stored] == ["z", "a", "b"]

    async def test_a_task_grant_and_a_tool_grant_keep_their_reach(self, repo, new_user, pg_engine):
        user = await repo.create(new_user())
        todo = new_object_id()
        await _sql(
            pg_engine,
            "INSERT INTO todos (id, user_id, title) VALUES (:id, :user, 't')",
            id=todo,
            user=user.id,
        )
        at = datetime(2026, 1, 1, tzinfo=UTC)
        task_grant = StandingPermission(
            id="t",
            scope=PermissionScope.TASK,
            todo_id=todo,
            integration="gmail",
            grant="mail ok",
            granted_at=at,
        )
        tool_grant = _permission("a", "send", at)

        returned = [
            await repo.add_standing_permission(user.id, task_grant),
            await repo.add_standing_permission(user.id, tool_grant),
        ]

        assert returned == [task_grant, tool_grant]
        stored = (await repo.get(user.id)).hil_preferences.standing_permissions
        assert sorted(stored, key=lambda p: p.id) == [tool_grant, task_grant]

    async def test_granting_to_a_missing_user_names_the_user(self, repo):
        missing = "0" * 24

        with pytest.raises(LookupError, match=f"^no user {missing} to hold a standing permission$"):
            await repo.add_standing_permission(missing, _permission("p", "send", datetime.now(UTC)))

    async def test_revoking_returns_the_grant_and_touches_only_that_users_grant(
        self, repo, new_user, pg_engine
    ):
        ann = await repo.create(new_user())
        bo = await repo.create(new_user())
        at = datetime(2026, 1, 1, tzinfo=UTC)
        mine = _permission("same-id", "send", at)
        await repo.add_standing_permission(ann.id, mine)
        await repo.add_standing_permission(ann.id, _permission("kept", "read", at))
        await repo.add_standing_permission(bo.id, _permission("same-id", "send", at))
        assert await repo.get(ann.id) is not None  # seed the entity cache

        assert await repo.remove_standing_permission(ann.id, "no-such") is None
        assert await repo.remove_standing_permission(ann.id, "same-id") == mine

        left = (await repo.get(ann.id)).hil_preferences.standing_permissions
        assert [p.id for p in left] == ["kept"]
        assert await _sql(
            pg_engine,
            "SELECT user_id, id FROM user_standing_permissions WHERE user_id = :id",
            id=bo.id,
        ) == [(bo.id, "same-id")]

    async def test_granting_takes_turns_on_the_users_row(self, repo, new_user, pg_engine):
        user = await repo.create(new_user())

        waited = await _held_back_by_a_row_share(
            pg_engine,
            user.id,
            lambda: repo.add_standing_permission(
                user.id, _permission("p", "send", datetime.now(UTC))
            ),
        )

        assert waited

    async def test_revoking_takes_turns_on_the_users_row(self, repo, new_user, pg_engine):
        user = await repo.create(new_user())
        await repo.add_standing_permission(user.id, _permission("p", "send", datetime.now(UTC)))

        waited = await _held_back_by_a_row_share(
            pg_engine, user.id, lambda: repo.remove_standing_permission(user.id, "p")
        )

        assert waited


class TestNurtureHistoryOrder:
    async def test_events_read_back_in_the_order_they_were_recorded(
        self, repo, new_user, pg_engine
    ):
        user = await repo.create(new_user())
        for event_id, step in ((2, "second"), (1, "first")):
            await _sql(
                pg_engine,
                "INSERT INTO user_nurture_events (id, user_id, step, at, status)"
                " OVERRIDING SYSTEM VALUE VALUES (:id, :user, :step, now(), 'sent')",
                id=event_id,
                user=user.id,
                step=step,
            )

        [stored] = await repo.find_by_ids([user.id])

        assert [event.step for event in stored.nurture.history] == ["first", "second"]


class TestLimitEmailSlot:
    async def test_only_an_unset_or_strictly_older_marker_can_be_claimed(self, repo, new_user):
        stale_before = datetime(2026, 6, 1, tzinfo=UTC)
        unset = await repo.create(new_user())
        older = await repo.create(new_user())
        on_edge = await repo.create(new_user())
        await repo.release_limit_email_slot(older.id, stale_before - timedelta(days=1))
        await repo.release_limit_email_slot(on_edge.id, stale_before)

        assert await repo.claim_limit_email_slot(unset.id, stale_before=stale_before) is True
        assert await repo.claim_limit_email_slot(older.id, stale_before=stale_before) is True
        assert await repo.claim_limit_email_slot(on_edge.id, stale_before=stale_before) is False
