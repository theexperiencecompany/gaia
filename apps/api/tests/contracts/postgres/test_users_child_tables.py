"""UserRepository's child tables and locked JSONB writes on real Postgres: the promises a relational store adds.

A user's onboarding, reached steps and platform links are rows of their own, read back into the
one UserDocument; deleting the user takes every row it owns. JSONB values changed key by key
are read under a row lock, so concurrent writers never bury each other.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation, present

from app.constants.hil import PermissionScope
from app.db.repositories.subscriptions import SubscriptionsRepository
from app.db.repositories.users import UserRepository
from app.models.hil_models import StandingPermission
from app.models.payment_models import SubscriptionDocument, SubscriptionStatus
from app.models.user_models import (
    BioStatus,
    OnboardingPhase,
    OnboardingPreferences,
    UserDocument,
)
from shared.py.analytics.catalog.onboarding import OnboardingStep
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

repo = UserRepository()
REACHED = datetime(2026, 3, 1, tzinfo=UTC)


async def _user() -> UserDocument:
    return await repo.create(UserDocument(email=f"{new_object_id()}@b.com", name="A"))


def _permission(tool: str, grant: str) -> StandingPermission:
    return StandingPermission(id=new_object_id(), scope=PermissionScope.APP, tool=tool, grant=grant)


class TestOnboardingSteps:
    async def test_a_step_is_stamped_once_and_read_back_on_the_user(self) -> None:
        user = await _user()

        assert await repo.record_onboarding_step(user.id, OnboardingStep.STARTED, REACHED)
        assert not await repo.record_onboarding_step(
            user.id, OnboardingStep.STARTED, REACHED + timedelta(days=1)
        )

        stored = await repo.get(user.id)
        assert stored is not None and stored.onboarding is not None
        assert stored.onboarding.steps_reached == {OnboardingStep.STARTED: REACHED}

    async def test_no_step_is_stamped_for_a_missing_user(self) -> None:
        assert not await repo.record_onboarding_step("0" * 24, OnboardingStep.STARTED, REACHED)

    async def test_a_reset_forgets_the_steps_so_the_next_run_stamps_again(self) -> None:
        user = await _user()
        await repo.record_onboarding_step(user.id, OnboardingStep.STARTED, REACHED)

        await repo.reset_onboarding(user.id)

        assert (present(await repo.get(user.id))).onboarding is None
        assert await repo.record_onboarding_step(user.id, OnboardingStep.STARTED, REACHED)


class TestStandingPermissions:
    async def test_the_same_reach_keeps_one_permission_in_the_newest_words(self) -> None:
        user = await _user()
        first = await repo.add_standing_permission(user.id, _permission("send", "send my mail"))

        kept = await repo.add_standing_permission(user.id, _permission("send", "just send it"))

        assert kept.id == first.id
        assert kept.grant == "just send it"
        stored = (present(await repo.get(user.id))).hil_preferences
        assert [(p.id, p.grant) for p in present(stored).standing_permissions] == [
            (first.id, "just send it")
        ]

    async def test_concurrent_grants_of_different_tools_both_land(self) -> None:
        user = await _user()

        await asyncio.gather(
            *(
                repo.add_standing_permission(user.id, _permission(f"tool-{n}", "yes"))
                for n in range(5)
            )
        )

        stored = (present(await repo.get(user.id))).hil_preferences
        assert sorted(p.tool or "" for p in present(stored).standing_permissions) == [
            f"tool-{n}" for n in range(5)
        ]

    async def test_concurrent_grants_of_one_reach_leave_one_permission(self) -> None:
        user = await _user()

        await asyncio.gather(
            *(
                repo.add_standing_permission(user.id, _permission("send", f"yes {n}"))
                for n in range(5)
            )
        )

        stored = (present(await repo.get(user.id))).hil_preferences
        assert [p.tool for p in present(stored).standing_permissions] == ["send"]

    async def test_concurrent_overrides_of_different_tools_both_land(self) -> None:
        user = await _user()

        await asyncio.gather(
            *(repo.set_hil_tool_override(user.id, f"tool-{n}", n % 2 == 0) for n in range(5))
        )

        stored = (present(await repo.get(user.id))).hil_preferences
        assert present(stored).tool_overrides == {f"tool-{n}": n % 2 == 0 for n in range(5)}

    async def test_dropping_a_connectors_allows_leaves_its_asks_and_everyone_elses_rules(
        self,
    ) -> None:
        user, other = await _user(), await _user()
        # "_" in an id is a character, not a wildcard that reaches connector:cX1.
        kept = {"connector:c_1:pr merge": True, "connector:cX1:pr create": False, "tool": False}
        for key, ask in {**kept, "connector:c_1:pr create": False}.items():
            await repo.set_hil_tool_override(user.id, key, ask)
        await repo.set_hil_tool_override(other.id, "connector:c_1:pr create", False)
        # Read first, so a stale cached copy would show.
        await repo.get(user.id)

        await repo.drop_hil_allows(user.id, "connector:c_1:")

        mine = present((present(await repo.get(user.id))).hil_preferences)
        theirs = present((present(await repo.get(other.id))).hil_preferences)
        assert mine.tool_overrides == kept
        assert theirs.tool_overrides == {"connector:c_1:pr create": False}

    async def test_removal_returns_the_permission_once(self) -> None:
        user = await _user()
        held = await repo.add_standing_permission(user.id, _permission("send", "yes"))

        assert await repo.remove_standing_permission(user.id, held.id) == held
        assert await repo.remove_standing_permission(user.id, held.id) is None

    async def test_a_grant_for_a_missing_user_fails_loud(self) -> None:
        with pytest.raises(LookupError):
            await repo.add_standing_permission("0" * 24, _permission("send", "yes"))


class TestNurtureAndLimitMarkers:
    async def test_a_step_completes_once_and_every_outcome_is_history(self) -> None:
        user = await _user()

        await repo.record_nurture_step(user.id, "day_1", at=REACHED, status="sent")
        await repo.record_nurture_step(user.id, "day_1", at=REACHED, status="skipped")

        state = present((present(await repo.get(user.id))).nurture)
        assert state.completed_steps == ["day_1"]
        assert [(entry.step, entry.at, entry.status) for entry in state.history] == [
            ("day_1", REACHED, "sent"),
            ("day_1", REACHED, "skipped"),
        ]

    async def test_concurrent_outcomes_are_all_recorded(self) -> None:
        user = await _user()

        await asyncio.gather(
            *(
                repo.record_nurture_step(user.id, f"day_{n}", at=REACHED, status="sent")
                for n in range(5)
            )
        )

        state = present((present(await repo.get(user.id))).nurture)
        assert sorted(state.completed_steps) == [f"day_{n}" for n in range(5)]
        assert len(state.history) == 5

    async def test_a_tier_promotes_only_upward(self) -> None:
        user = await _user()

        assert await repo.record_activity_tier_promotion(user.id, "silver", []) is not None
        assert await repo.record_activity_tier_promotion(user.id, "bronze", []) is None
        promoted = await repo.record_activity_tier_promotion(user.id, "gold", ["silver"])
        assert promoted is not None and promoted.highest_activity_tier == "gold"


class TestAccountDeletion:
    async def test_deleting_the_user_takes_every_row_it_owns(self, make_user: MakeUser) -> None:
        user = await _user()
        bystander = await _user()
        await repo.complete_onboarding(
            user.id,
            phase=OnboardingPhase.COMPLETED,
            bio_status=BioStatus.PENDING,
            preferences=OnboardingPreferences(profession="eng"),
        )
        await repo.record_onboarding_step(user.id, OnboardingStep.STARTED, REACHED)
        await repo.link_platform(user.id, "telegram", {"id": "tg-1"}, REACHED)
        await SubscriptionsRepository().create(
            SubscriptionDocument(
                dodo_subscription_id="sub_1",
                user_id=user.id,
                product_id="pdt_pro",
                status=SubscriptionStatus.ACTIVE,
                created_at=REACHED,
            )
        )
        await make_user(bystander.id)

        before = await repo.count_rows_deleted_with(user.id)
        assert {
            table: n
            for table, n in before.items()
            if table in {"users", "user_onboarding", "user_platform_links", "subscriptions"}
        } == {"users": 1, "user_onboarding": 1, "user_platform_links": 1, "subscriptions": 1}

        assert await repo.delete(user.id)

        assert set((await repo.count_rows_deleted_with(user.id)).values()) == {0}
        assert await repo.get(user.id) is None
        assert await repo.get_by_platform_id("telegram", "tg-1") is None
        assert (await repo.count_rows_deleted_with(bystander.id))["users"] == 1


class TestOwnership:
    async def test_the_tables_older_than_alembic_are_owned_by_the_user(self) -> None:
        user = await _user()

        owned = set(await repo.count_rows_deleted_with(user.id))

        assert {"memories", "mcp_credentials", "bridge_devices"} <= owned

    async def test_onboarding_names_its_getting_started_conversation(
        self, pg_engine: AsyncEngine
    ) -> None:
        user = await _user()
        conversation_id = "11111111-2222-3333-4444-555555555555"
        await ensure_postgres_conversation(pg_engine, conversation_id, user.id)

        stored = await repo.set_first_conversation_id(user.id, conversation_id)

        assert stored is not None and stored.onboarding is not None
        assert stored.onboarding.getting_started_conversation_id == conversation_id
