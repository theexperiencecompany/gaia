"""The cached Postgres bases on real Postgres and Redis: read-through, and refresh only after commit.

No billing table is cached, so test-only cached repositories ride the checkout_sessions
(user-scoped) and subscription_plans (global) tables.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.redis import redis_cache
from app.db.repositories.cache import CachePolicy, cached_query
from app.db.repositories.postgres_cached_base import (
    CachedPostgresRepository,
    CachedUserScopedPostgresRepository,
)
from app.db.tables.billing import CheckoutSessionRow, SubscriptionPlanRow
from app.db.unit_of_work import unit_of_work
from app.models.payment_models import (
    CheckoutSessionDocument,
    PlanDocument,
    PlanDuration,
    PlanTier,
    PlanUpdate,
)
from app.utils.errors import RepositoryMisconfiguredError
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

SESSION_POLICY = CachePolicy(prefix="pgcache_sessions")
PLAN_POLICY = CachePolicy(prefix="pgcache_plans")


class CachedSessions(
    CachedUserScopedPostgresRepository[CheckoutSessionDocument, CheckoutSessionDocument]
):
    table = CheckoutSessionRow
    document_model = CheckoutSessionDocument
    update_model = CheckoutSessionDocument
    uses_object_id = True
    cache_policy = SESSION_POLICY

    @cached_query(list[CheckoutSessionDocument])
    async def list_cached(self, user_id: str) -> list[CheckoutSessionDocument]:
        return await self._find(CheckoutSessionRow.user_id == user_id)


class CachedPlans(CachedPostgresRepository[PlanDocument, PlanUpdate]):
    table = SubscriptionPlanRow
    document_model = PlanDocument
    update_model = PlanUpdate
    uses_object_id = True
    cache_policy = PLAN_POLICY


sessions = CachedSessions()
plans = CachedPlans()


def _plan(name: str = "Pro") -> PlanDocument:
    now = datetime.now(UTC)
    return PlanDocument(
        name=name,
        plan_type=PlanTier.PRO,
        amount=3000,
        currency="USD",
        duration=PlanDuration.MONTHLY,
        created_at=now,
        updated_at=now,
    )


def _session(user_id: str) -> CheckoutSessionDocument:
    return CheckoutSessionDocument(user_id=user_id, session_id=f"cks_{new_object_id()}")


async def _set_amount_behind_the_repository(engine: AsyncEngine, plan_id: str, amount: int) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE subscription_plans SET amount = :amount WHERE id = :id"),
            {"amount": amount, "id": plan_id},
        )


class TestReadThrough:
    async def test_a_get_fills_the_entity_cache_and_the_next_get_is_served_from_it(
        self, pg_engine: AsyncEngine, redis: Redis
    ) -> None:
        created = await plans.create(_plan())
        await redis.delete(PLAN_POLICY.entity_key("global", created.id))

        assert await plans.get(created.id) == created
        await _set_amount_behind_the_repository(pg_engine, created.id, 1)

        served = await plans.get(created.id)
        assert served is not None and served.amount == 3000

    async def test_redis_down_degrades_to_postgres(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(redis_cache, "redis", None)
        created = await plans.create(_plan())

        assert await plans.get(created.id) == created


class TestEntityVersionAndTtl:
    async def test_every_committed_write_bumps_the_entity_version(self, redis: Redis) -> None:
        created = await plans.create(_plan())
        version_key = PLAN_POLICY.version_key("global", created.id)
        assert int(await redis.get(version_key)) == 1

        await plans.update(created.id, PlanUpdate(amount=4000))
        assert int(await redis.get(version_key)) == 2

        await plans.delete(created.id)
        assert int(await redis.get(version_key)) == 3

    async def test_a_stored_after_image_expires_with_the_policys_entity_ttl(
        self, redis: Redis
    ) -> None:
        created = await plans.create(_plan())

        ttl = await redis.ttl(PLAN_POLICY.entity_key("global", created.id))

        assert PLAN_POLICY.entity_ttl - 60 < ttl <= PLAN_POLICY.entity_ttl

    async def test_a_read_of_a_missing_row_caches_nothing(self, redis: Redis) -> None:
        missing = new_object_id()

        assert await plans.get(missing) is None
        assert await redis.get(PLAN_POLICY.entity_key("global", missing)) is None


class TestOwnership:
    async def test_a_cold_read_by_another_user_finds_nothing(self, make_user: MakeUser) -> None:
        owner, stranger = await make_user(new_object_id()), await make_user(new_object_id())
        created = await sessions.create(_session(owner))

        assert await sessions.get(created.id, user_id=stranger) is None

    async def test_a_read_inside_a_unit_that_wrote_the_strangers_scope_finds_nothing(
        self, make_user: MakeUser
    ) -> None:
        owner, stranger = await make_user(new_object_id()), await make_user(new_object_id())
        created = await sessions.create(_session(owner))

        @unit_of_work
        async def write_and_read() -> None:
            await sessions.create(_session(stranger))
            assert await sessions.get(created.id, user_id=stranger) is None

        await write_and_read()

    async def test_another_users_update_and_delete_leave_the_row_alone(
        self, make_user: MakeUser
    ) -> None:
        owner, stranger = await make_user(new_object_id()), await make_user(new_object_id())
        created = await sessions.create(_session(owner))
        renamed = CheckoutSessionDocument(user_id=stranger, session_id="cks_renamed")

        assert await sessions.update(created.id, user_id=stranger, update=renamed) is None
        assert await sessions.delete(created.id, user_id=stranger) is False

        assert await sessions.get(created.id, user_id=owner) == created

    async def test_deleting_one_row_leaves_the_owners_others(self, make_user: MakeUser) -> None:
        owner = await make_user(new_object_id())
        doomed, kept = (
            await sessions.create(_session(owner)),
            await sessions.create(_session(owner)),
        )

        assert await sessions.delete(doomed.id, user_id=owner) is True

        assert await sessions.get(kept.id, user_id=owner) == kept

    async def test_a_read_that_names_no_user_is_refused(self, make_user: MakeUser) -> None:
        owner = await make_user(new_object_id())
        created = await sessions.create(_session(owner))

        with pytest.raises(RepositoryMisconfiguredError) as refused:
            await sessions._read_entity(created.id, None)

        assert refused.value.message == "CachedSessions read names no user_id"
        assert refused.value.why == "a cached user-scoped read must say whose cache it reads"


class TestDefinition:
    def test_a_cached_repository_without_a_cache_policy_is_refused(self) -> None:
        with pytest.raises(RepositoryMisconfiguredError) as refused:

            class Unset(CachedPostgresRepository[PlanDocument, PlanUpdate]):
                table = SubscriptionPlanRow
                document_model = PlanDocument
                update_model = PlanUpdate
                uses_object_id = True

        assert refused.value.message == "Unset is a cached repository without a cache_policy"
        assert refused.value.fix == "set cache_policy = CachePolicy(...) on Unset"

    def test_an_abstract_cached_base_needs_neither_a_policy_nor_a_table(self) -> None:
        class Base(CachedPostgresRepository[PlanDocument, PlanUpdate], abstract=True):
            pass

        assert Base.__name__ == "Base"

    def test_an_unknown_class_keyword_is_refused(self) -> None:
        with pytest.raises(TypeError):

            class Stray(CachedPostgresRepository[PlanDocument, PlanUpdate], unknown=True):
                table = SubscriptionPlanRow
                document_model = PlanDocument
                update_model = PlanUpdate
                uses_object_id = True
                cache_policy = PLAN_POLICY


class TestWrites:
    async def test_an_update_stores_the_after_image_and_bumps_the_generation(
        self, redis: Redis
    ) -> None:
        created = await plans.create(_plan())
        generation = int(await redis.get(PLAN_POLICY.generation_key("global")) or 0)

        updated = await plans.update(created.id, PlanUpdate(amount=4000))

        cached = await redis.get(PLAN_POLICY.entity_key("global", created.id))
        assert cached is not None and PlanDocument.model_validate_json(cached) == updated
        assert int(await redis.get(PLAN_POLICY.generation_key("global"))) == generation + 1

    async def test_a_delete_evicts_the_entity(self, redis: Redis, make_user: MakeUser) -> None:
        owner = await make_user(new_object_id())
        created = await sessions.create(_session(owner))
        await sessions.get(created.id, user_id=owner)

        assert await sessions.delete(created.id, user_id=owner) is True
        assert await redis.get(SESSION_POLICY.entity_key(owner, created.id)) is None
        assert await sessions.get(created.id, user_id=owner) is None


class TestInsideAUnit:
    async def test_the_unit_reads_its_own_write_past_the_cached_copy(self) -> None:
        created = await plans.create(_plan())
        await plans.get(created.id)

        @unit_of_work
        async def update_then_read() -> PlanDocument | None:
            await plans.update(created.id, PlanUpdate(amount=5000))
            return await plans.get(created.id)

        inside = await update_then_read()
        assert inside is not None and inside.amount == 5000

    async def test_the_cache_is_untouched_until_commit(self, redis: Redis) -> None:
        created = await plans.create(_plan())
        key = PLAN_POLICY.entity_key("global", created.id)
        before = await redis.get(key)

        @unit_of_work
        async def update() -> None:
            await plans.update(created.id, PlanUpdate(amount=5000))
            assert await redis.get(key) == before

        await update()

        after = await redis.get(key)
        assert after is not None and PlanDocument.model_validate_json(after).amount == 5000

    async def test_a_rolled_back_write_never_reaches_the_cache(self, redis: Redis) -> None:
        created = await plans.create(_plan())
        key = PLAN_POLICY.entity_key("global", created.id)
        generation = await redis.get(PLAN_POLICY.generation_key("global"))

        @unit_of_work
        async def rolls_back() -> None:
            await plans.update(created.id, PlanUpdate(amount=9999))
            raise RuntimeError("the unit fails after the write")

        with pytest.raises(RuntimeError):
            await rolls_back()

        cached = await redis.get(key)
        assert cached is not None and PlanDocument.model_validate_json(cached).amount == 3000
        assert await redis.get(PLAN_POLICY.generation_key("global")) == generation
        stored = await plans.get(created.id)
        assert stored is not None and stored.amount == 3000

    async def test_a_cached_finder_sees_the_units_own_insert(self, make_user: MakeUser) -> None:
        owner = await make_user(new_object_id())
        await sessions.create(_session(owner))
        assert len(await sessions.list_cached(owner)) == 1

        @unit_of_work
        async def create_and_list() -> None:
            await sessions.create(_session(owner))
            assert len(await sessions.list_cached(owner)) == 2

        await create_and_list()

        assert len(await sessions.list_cached(owner)) == 2
