"""Contract of the Postgres repository base, run on real Postgres through the billing tables.

The base's promises (typed documents in and out, ids, typed errors, partial
updates, user isolation) plus the ones only a relational store can make: one statement per read.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import assert_num_db_calls

from app.constants.payments import CLAIMED_STATUS
import app.db.postgresql as postgresql_module
from app.db.repositories.checkout_sessions import CheckoutSessionsRepository
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.repositories.instance_settings import InstanceSettingsRepository
from app.db.repositories.notifications import notification_repository
from app.db.repositories.plans import PlansRepository
from app.db.repositories.postgres_base import PostgresRepository
from app.db.repositories.processed_webhooks import ProcessedWebhooksRepository
from app.db.tables.billing import ProcessedWebhookRow, SubscriptionPlanRow
from app.models.document_models import StoredDocument
from app.models.payment_models import (
    CheckoutSessionDocument,
    PlanDocument,
    PlanDuration,
    PlanTier,
    PlanUpdate,
    ProcessedWebhookDocument,
    ProcessedWebhookUpdate,
)
from app.models.runtime_models import InstanceSettingsUpdate
from app.models.webhook_models import WebhookProcessingStatus
from app.utils.errors import EmptyUpdateError, MalformedIdError, RepositoryMisconfiguredError
from shared.py.ids import is_object_id, new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")


def _webhook(webhook_id: str) -> ProcessedWebhookDocument:
    return ProcessedWebhookDocument(
        webhook_id=webhook_id,
        event_type="subscription.active",
        status=CLAIMED_STATUS,
        processed_at=datetime.now(UTC),
    )


def _plan(**overrides: object) -> PlanDocument:
    now = datetime.now(UTC)
    fields: dict[str, object] = {
        "name": "Pro",
        "plan_type": PlanTier.PRO,
        "amount": 3000,
        "currency": "USD",
        "duration": PlanDuration.MONTHLY,
        "features": ["chat", "workflows"],
        "created_at": now,
        "updated_at": now,
    }
    return PlanDocument.model_validate({**fields, **overrides})


def _session(user_id: str, **overrides: object) -> CheckoutSessionDocument:
    fields: dict[str, object] = {
        "user_id": user_id,
        "session_id": f"cks_{new_object_id()}",
        "product_id": "pdt_pro",
    }
    return CheckoutSessionDocument.model_validate({**fields, **overrides})


class TestGlobalRepository:
    async def test_create_returns_the_stored_document_under_a_fresh_object_id(self) -> None:
        created = await PlansRepository().create(_plan())

        assert type(created) is PlanDocument
        assert is_object_id(created.id)
        assert created.plan_type is PlanTier.PRO
        assert created.features == ["chat", "workflows"]

    async def test_get_reads_back_every_field(self) -> None:
        repo = PlansRepository()
        created = await repo.create(_plan(description="Everything", max_users=3))

        assert await repo.get(created.id) == created

    @pytest.mark.parametrize("doc_id", ["", "not-an-id", "0" * 24])
    async def test_an_id_naming_no_row_reads_writes_and_deletes_nothing(self, doc_id: str) -> None:
        repo = PlansRepository()

        assert await repo.get(doc_id) is None
        assert await repo.update(doc_id, PlanUpdate(is_active=False)) is None
        assert await repo.delete(doc_id) is False

    async def test_update_sets_only_the_fields_it_names_and_moves_updated_at(self) -> None:
        repo = PlansRepository()
        created = await repo.create(_plan())
        await asyncio.sleep(0.01)

        updated = await repo.update(created.id, PlanUpdate(amount=4000))

        assert updated is not None
        assert updated.amount == 4000
        assert updated.model_dump(exclude={"amount", "updated_at"}) == created.model_dump(
            exclude={"amount", "updated_at"}
        )
        assert updated.updated_at > created.updated_at
        assert updated.created_at == created.created_at

    async def test_an_update_that_sets_nothing_is_refused(self) -> None:
        repo = PlansRepository()
        created = await repo.create(_plan())

        with pytest.raises(EmptyUpdateError):
            await repo.update(created.id, PlanUpdate())

    async def test_timestamps_come_back_aware_utc(self) -> None:
        created = await PlansRepository().create(_plan())

        for value in (created.created_at, created.updated_at):
            assert value.utcoffset() == timedelta(0)

    async def test_delete_then_get_is_none_and_count_follows(self) -> None:
        repo = PlansRepository()
        kept = await repo.create(_plan(name="Kept"))
        gone = await repo.create(_plan(name="Gone"))

        assert await repo.delete(gone.id) is True
        assert await repo.get(gone.id) is None
        assert await repo.count() == 1
        assert await repo.get(kept.id) == kept

    async def test_a_business_key_identity_addresses_the_row(self) -> None:
        repo = ProcessedWebhooksRepository()
        await repo.create(_webhook("wh_identity"))

        updated = await repo.update(
            "wh_identity", ProcessedWebhookUpdate(status=WebhookProcessingStatus.PROCESSED)
        )

        assert updated is not None and updated.status == "processed"
        assert await repo.delete("wh_identity") is True

    async def test_upsert_inserts_then_updates_by_identity(self) -> None:
        repo = InstanceSettingsRepository()

        await repo.upsert("upsert_key", InstanceSettingsUpdate(value={"n": 1}))
        await repo.upsert("upsert_key", InstanceSettingsUpdate(value={"n": 2}))

        stored = await repo.get("upsert_key")
        assert stored is not None
        assert stored.value == {"n": 2}
        assert await repo.count() == 1

    async def test_upsert_refuses_a_malformed_identity(self) -> None:
        with pytest.raises(MalformedIdError):
            await PlansRepository().upsert("not-an-id", PlanUpdate(is_active=False))


class TestErrors:
    async def test_a_unique_violation_is_already_exists(self) -> None:
        repo = ProcessedWebhooksRepository()
        await repo.create(_webhook("wh_dup"))

        with pytest.raises(AlreadyExistsError):
            await repo.create(_webhook("wh_dup"))

    async def test_a_missing_owner_is_a_repository_error_not_already_exists(self) -> None:
        with pytest.raises(RepositoryError) as caught:
            await CheckoutSessionsRepository().create(_session(new_object_id()))

        assert type(caught.value) is RepositoryError
        assert caught.value.__cause__ is not None

    async def test_an_unreachable_database_is_a_repository_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dead = create_async_engine("postgresql+asyncpg://gaia:gaia@127.0.0.1:1/none")

        async def accessor() -> AsyncEngine:
            return dead

        monkeypatch.setattr(postgresql_module, "get_postgresql_engine", accessor)
        with pytest.raises(RepositoryError):
            await PlansRepository().count()


class TestUserScopedRepository:
    async def test_another_users_row_is_invisible_to_every_operation(
        self, make_user: MakeUser
    ) -> None:
        repo = CheckoutSessionsRepository()
        owner = await make_user(new_object_id())
        created = await repo.create(_session(owner))
        stranger = new_object_id()

        assert await repo.get(created.id, user_id=stranger) is None
        assert await repo.update(created.id, user_id=stranger, update=_session(owner)) is None
        assert await repo.delete(created.id, user_id=stranger) is False
        assert await repo.count_for_user(stranger) == 0
        assert await repo.get(created.id, user_id=owner) == created

    async def test_list_for_user_sorts_and_pages(self, make_user: MakeUser) -> None:
        repo = CheckoutSessionsRepository()
        owner = await make_user(new_object_id())
        base = datetime(2026, 1, 1, tzinfo=UTC)
        for day in (2, 0, 1):
            await repo.create(
                _session(owner, session_id=f"s{day}", created_at=base + timedelta(days=day))
            )

        newest_first = await repo.list_for_user(owner, sort=[("created_at", -1)], limit=2)
        second_page = await repo.list_for_user(owner, sort=[("created_at", -1)], limit=2, skip=2)

        assert [s.session_id for s in newest_first] == ["s2", "s1"]
        assert [s.session_id for s in second_page] == ["s0"]


class TestOneStatementPerRead:
    async def test_get_and_finders_each_send_one_statement(
        self, pg_engine: AsyncEngine, make_user: MakeUser
    ) -> None:
        plans = PlansRepository()
        created = await plans.create(_plan())
        owner = await make_user(new_object_id())
        sessions = CheckoutSessionsRepository()
        await sessions.create(_session(owner))

        with assert_num_db_calls(1, pg_engine.sync_engine):
            await plans.get(created.id)
        with assert_num_db_calls(1, pg_engine.sync_engine):
            await plans.list_plans()
        with assert_num_db_calls(1, pg_engine.sync_engine):
            await sessions.list_recent_for_user(owner, limit=5)


class TestMisconfiguration:
    def test_a_document_field_with_no_column_is_refused_at_class_creation(self) -> None:
        class Stray(StoredDocument):
            webhook_id: str
            not_a_column: str = ""

        with pytest.raises(RepositoryMisconfiguredError, match="not_a_column"):

            class _Repo(PostgresRepository[Stray, ProcessedWebhookUpdate]):
                table = ProcessedWebhookRow
                document_model = Stray
                update_model = ProcessedWebhookUpdate
                uses_object_id = True

    def test_a_document_that_allows_extra_fields_is_refused(self) -> None:
        class Loose(StoredDocument, extra="allow"):
            name: str

        with pytest.raises(RepositoryMisconfiguredError, match="allows extra fields"):

            class _Repo(PostgresRepository[Loose, PlanUpdate]):
                table = SubscriptionPlanRow
                document_model = Loose
                update_model = PlanUpdate
                uses_object_id = True

    def test_a_table_keyed_by_a_business_key_that_also_keeps_an_id_is_refused(self) -> None:
        with pytest.raises(RepositoryMisconfiguredError, match="also has an id"):

            class _Repo(PostgresRepository[PlanDocument, PlanUpdate]):
                table = SubscriptionPlanRow
                document_model = PlanDocument
                update_model = PlanUpdate
                uses_object_id = True
                identity_field = "dodo_product_id"


class TestOrdering:
    def test_a_column_that_is_never_null_orders_plainly_so_its_index_serves_the_sort(self) -> None:
        """Regression: NULLS LAST on a NOT NULL column kept every ascending index from serving a newest-first list."""
        (newest_first,) = notification_repository._order_by([("created_at", -1)])

        assert (
            str(newest_first.compile(dialect=postgresql.dialect()))
            == "notifications.created_at DESC"
        )

    def test_a_nullable_column_still_orders_its_nulls_below_every_value(self) -> None:
        (latest_read,) = notification_repository._order_by([("read_at", -1)])

        assert str(latest_read.compile(dialect=postgresql.dialect())) == (
            "notifications.read_at DESC NULLS LAST"
        )
