"""Contract of the Postgres repository base, run on real Postgres through the billing tables.

The base's promises (typed documents in and out, ids, typed errors, partial
updates, user isolation) plus the ones only a relational store can make: one statement per read.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast

from pydantic import BaseModel
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.sql.expression import ClauseElement
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import assert_num_db_calls

from app.constants.payments import CLAIMED_STATUS
import app.db.postgresql as postgresql_module
from app.db.postgresql import Base
from app.db.repositories.checkout_sessions import CheckoutSessionsRepository
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.repositories.instance_settings import InstanceSettingsRepository
from app.db.repositories.notifications import notification_repository
from app.db.repositories.plans import PlansRepository
from app.db.repositories.postgres_base import PostgresRepository
from app.db.repositories.processed_webhooks import ProcessedWebhooksRepository
from app.db.repositories.reminders import RemindersRepository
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
        with pytest.raises(MalformedIdError) as caught:
            await PlansRepository().upsert("not-an-id", PlanUpdate(is_active=False))

        assert str(caught.value) == (
            "cannot upsert PlansRepository under the malformed id 'not-an-id'"
        )

    async def test_an_update_changes_only_the_row_it_names(self) -> None:
        repo = PlansRepository()
        target = await repo.create(_plan(name="Target"))
        bystander = await repo.create(_plan(name="Bystander"))

        await repo.update(target.id, PlanUpdate(amount=1))

        assert (await repo.get(bystander.id)) == bystander


class TestGlobalRepositoryPrimitives:
    async def test_find_with_no_arguments_returns_every_row_unpaged(self) -> None:
        repo = PlansRepository()
        for name in ("A", "B", "C"):
            await repo.create(_plan(name=name))

        assert len(await repo._find()) == 3

    async def test_a_limit_without_a_sort_is_refused_by_name(self) -> None:
        with pytest.raises(ValueError) as caught:
            await PlansRepository()._find(limit=1)

        assert str(caught.value) == "a limit without a sort picks arbitrary rows: name the sort"

    async def test_an_empty_update_names_what_is_wrong_and_how_to_fix_it(self) -> None:
        repo = PlansRepository()
        created = await repo.create(_plan())

        with pytest.raises(EmptyUpdateError) as caught:
            await repo.update(created.id, PlanUpdate())

        assert caught.value.message == "update contains no fields to set"
        assert (
            caught.value.why == "a write that changes nothing is a bug (a typo'd or empty update)"
        )
        assert caught.value.fix == "set at least one field on the update model"

    async def test_a_write_naming_only_updated_at_is_a_touch_of_the_identity(self) -> None:
        class OnlyUpdatedAt(BaseModel):
            updated_at: datetime

        values = PlansRepository()._set_values(OnlyUpdatedAt(updated_at=datetime.now(UTC)))

        assert list(values) == ["id"]

    async def test_a_touch_with_no_values_assigns_the_identity_to_itself(self) -> None:
        values = PlansRepository()._touching({})

        assert list(values) == ["id"]
        assert str(values["id"]) == "subscription_plans.id"

    async def test_a_nested_model_in_a_json_column_keeps_only_the_fields_that_were_set(
        self,
    ) -> None:
        class Inner(BaseModel):
            a: int = 1
            b: int = 2

        class Nested(BaseModel):
            value: Inner

        dumped = InstanceSettingsRepository()._dump(Nested(value=Inner(a=5)), exclude_unset=True)

        assert dumped["value"] == {"a": 5}

    async def test_a_result_without_a_rowcount_counts_zero_rows(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = PlansRepository()

        async def execute(statement: object) -> object:
            return object()

        monkeypatch.setattr(repo, "_execute", execute)

        assert await repo._rowcount(repo._delete_statement()) == 0

    async def test_an_insert_that_returns_no_row_is_a_repository_error_naming_the_table(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = PlansRepository()

        async def returns_nothing(statement: object) -> None:
            return None

        monkeypatch.setattr(repo, "_one", returns_nothing)

        with pytest.raises(RepositoryError) as caught:
            await repo.create(_plan())

        assert str(caught.value) == "subscription_plans insert returned no row"


class TestErrors:
    async def test_a_unique_violation_is_already_exists(self) -> None:
        repo = ProcessedWebhooksRepository()
        await repo.create(_webhook("wh_dup"))

        with pytest.raises(AlreadyExistsError) as caught:
            await repo.create(_webhook("wh_dup"))

        assert str(caught.value).startswith("IntegrityError: ")
        assert "duplicate key" in str(caught.value)

    async def test_a_missing_owner_is_a_repository_error_not_already_exists(self) -> None:
        with pytest.raises(RepositoryError) as caught:
            await CheckoutSessionsRepository().create(_session(new_object_id()))

        assert type(caught.value) is RepositoryError
        assert caught.value.__cause__ is not None
        assert str(caught.value).startswith("IntegrityError: ")
        assert "foreign key" in str(caught.value)

    async def test_an_unreachable_database_is_a_repository_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dead = create_async_engine("postgresql+asyncpg://gaia:gaia@127.0.0.1:1/none")

        async def accessor() -> AsyncEngine:
            return dead

        monkeypatch.setattr(postgresql_module, "get_postgresql_engine", accessor)
        with pytest.raises(RepositoryError):
            await PlansRepository().count()


class TestDriverErrorTranslation:
    async def test_a_repository_defined_later_translates_driver_errors_too(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class _Plans(PlansRepository):
            pass

        dead = create_async_engine("postgresql+asyncpg://gaia:gaia@127.0.0.1:1/none")

        async def accessor() -> AsyncEngine:
            return dead

        monkeypatch.setattr(postgresql_module, "get_postgresql_engine", accessor)
        with pytest.raises(RepositoryError):
            await _Plans().count()

    async def test_a_method_a_later_repository_adds_translates_driver_errors(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class _Plans(PlansRepository):
            async def how_many(self) -> int:
                return await self._count()

        dead = create_async_engine("postgresql+asyncpg://gaia:gaia@127.0.0.1:1/none")

        async def accessor() -> AsyncEngine:
            return dead

        monkeypatch.setattr(postgresql_module, "get_postgresql_engine", accessor)
        with pytest.raises(RepositoryError):
            await _Plans().how_many()


class TestExists:
    async def test_an_unfiltered_check_sees_any_row_of_the_table(self) -> None:
        repo = PlansRepository()
        assert await repo._exists() is False

        await repo.create(_plan())

        assert await repo._exists() is True


class TestInsertValues:
    def test_a_business_keyed_document_without_its_key_is_refused_by_name(self) -> None:
        keyless = ProcessedWebhookDocument.model_construct(
            webhook_id="", event_type="x", status=CLAIMED_STATUS, processed_at=datetime.now(UTC)
        )

        with pytest.raises(MalformedIdError) as caught:
            ProcessedWebhooksRepository()._insert_values(keyless)

        assert str(caught.value) == (
            "ProcessedWebhooksRepository cannot generate its webhook_id; "
            "the document must carry one"
        )

    def test_created_at_is_the_statements_now_unless_the_caller_dated_the_row(self) -> None:
        repo = CheckoutSessionsRepository()
        dated = datetime(2026, 1, 1, tzinfo=UTC)

        assert (
            repo._insert_values(_session(new_object_id(), created_at=dated))["created_at"] == dated
        )
        assert not isinstance(
            repo._insert_values(_session(new_object_id()))["created_at"], datetime
        )


class TestFindOne:
    async def test_it_reads_at_most_one_row(self, monkeypatch: pytest.MonkeyPatch) -> None:
        repo = PlansRepository()
        sent: list[ClauseElement] = []

        async def capture(statement: ClauseElement) -> None:
            sent.append(statement)

        monkeypatch.setattr(repo, "_one", capture)
        await repo._find_one(sort=[("amount", 1)])

        compiled = sent[0].compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
        assert str(compiled).rstrip().endswith("LIMIT 1")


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

    async def test_the_owner_updates_counts_and_lists_only_their_own_rows(
        self, make_user: MakeUser
    ) -> None:
        repo = CheckoutSessionsRepository()
        owner = await make_user(new_object_id())
        other = await make_user(new_object_id())
        mine = await repo.create(_session(owner, session_id="mine_1"))
        await repo.create(_session(owner, session_id="mine_2"))
        await repo.create(_session(other, session_id="theirs_1"))

        updated = await repo.update(
            mine.id,
            user_id=owner,
            update=_session(owner, session_id="mine_1", product_id="pdt_new"),
        )

        assert updated is not None and updated.product_id == "pdt_new"
        assert await repo.count_for_user(owner) == 2
        assert await repo.count_for_user(other) == 1
        listed = await repo.list_for_user(owner)
        assert sorted(s.session_id for s in listed) == ["mine_1", "mine_2"]

    @pytest.mark.regression
    async def test_a_read_that_names_no_user_is_refused_not_answered_with_anybodys_row(
        self, make_user: MakeUser
    ) -> None:
        """Found by mutation: a get without a user_id dropped the owner check and found the row."""
        repo = CheckoutSessionsRepository()
        session = await repo.create(_session(await make_user(new_object_id())))

        with pytest.raises(RepositoryMisconfiguredError) as refused:
            await repo._read_entity(session.id, None)

        assert refused.value.message == "CheckoutSessionsRepository read names no user_id"
        assert refused.value.why == "a user-scoped read must say whose rows it reads"

    async def test_a_delete_removes_only_the_owners_named_row(self, make_user: MakeUser) -> None:
        repo = CheckoutSessionsRepository()
        owner = await make_user(new_object_id())
        other = await make_user(new_object_id())
        gone = await repo.create(_session(owner, session_id="gone"))
        kept = await repo.create(_session(owner, session_id="kept"))
        theirs = await repo.create(_session(other, session_id="theirs"))

        assert await repo.delete(gone.id, user_id=owner) is True

        assert await repo.get(gone.id, user_id=owner) is None
        assert await repo.get(kept.id, user_id=owner) == kept
        assert await repo.get(theirs.id, user_id=other) == theirs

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

    def test_a_repository_missing_classvars_names_each_one_and_how_to_set_it(self) -> None:
        with pytest.raises(RepositoryMisconfiguredError) as caught:

            class _Bad(PostgresRepository[PlanDocument, PlanUpdate]):
                document_model = PlanDocument
                update_model = PlanUpdate

        assert caught.value.message == "_Bad is missing repository ClassVars: table, uses_object_id"
        assert caught.value.fix == "set table, uses_object_id on _Bad"

    def test_a_false_uses_object_id_is_set_not_missing(self) -> None:
        class _NoObjectIds(PlansRepository):
            uses_object_id = False

        assert _NoObjectIds.uses_object_id is False

    def test_a_table_that_maps_no_table_is_refused_by_name(self) -> None:
        with pytest.raises(RepositoryMisconfiguredError) as caught:

            class _Bad(PostgresRepository[PlanDocument, PlanUpdate]):
                table = cast("type[Base]", SimpleNamespace(__table__=object()))
                document_model = PlanDocument
                update_model = PlanUpdate
                uses_object_id = True

        assert caught.value.message == "_Bad.table maps no Table"

    def test_generated_columns_are_exactly_the_computed_ones(self) -> None:
        # Defined here, not at import, so the class setup runs inside the test.
        class _Reminders(RemindersRepository):
            pass

        class _Plans(PlansRepository):
            pass

        assert _Reminders._generated_columns == frozenset(("title", "body"))
        assert _Plans._generated_columns == frozenset()

    def test_extra_fields_error_names_the_model_and_the_table_and_how_to_fix(self) -> None:
        class Loose(StoredDocument, extra="allow"):
            name: str

        with pytest.raises(RepositoryMisconfiguredError) as caught:

            class _Repo(PostgresRepository[Loose, PlanUpdate]):
                table = SubscriptionPlanRow
                document_model = Loose
                update_model = PlanUpdate
                uses_object_id = True

        assert caught.value.message == "Loose allows extra fields SubscriptionPlanRow cannot store"
        assert caught.value.fix == "declare every stored field on the document model"

    def test_unmapped_fields_error_lists_each_one_sorted(self) -> None:
        class Stray(StoredDocument):
            webhook_id: str
            b_stray: str = ""
            a_stray: str = ""

        with pytest.raises(RepositoryMisconfiguredError) as caught:

            class _Repo(PostgresRepository[Stray, ProcessedWebhookUpdate]):
                table = ProcessedWebhookRow
                document_model = Stray
                update_model = ProcessedWebhookUpdate
                uses_object_id = True

        assert caught.value.message == (
            "_Repo: a_stray, b_stray, id have no column in processed_webhooks"
        )
        assert (
            caught.value.fix
            == "add the columns in a migration, or drop the fields from the document"
        )

    def test_blank_is_null_on_a_missing_or_not_nullable_column_is_refused(self) -> None:
        with pytest.raises(RepositoryMisconfiguredError) as caught:

            class _Repo(PlansRepository):
                blank_is_null = frozenset(("name", "zzz_missing"))

        assert caught.value.message == (
            "_Repo.blank_is_null names name, zzz_missing, not nullable columns of subscription_plans"
        )

    def test_blank_is_null_on_a_nullable_column_is_accepted(self) -> None:
        class _Repo(PlansRepository):
            blank_is_null = frozenset(("description",))

        assert _Repo.blank_is_null == frozenset(("description",))

    def test_an_identity_field_that_is_not_a_column_is_refused(self) -> None:
        with pytest.raises(RepositoryMisconfiguredError) as caught:

            class _Repo(ProcessedWebhooksRepository):
                identity_field = "no_such_column"

        assert caught.value.message == "_Repo.identity_field 'no_such_column' is not a column"

    def test_the_id_keyed_and_the_business_keyed_layouts_are_both_accepted(self) -> None:
        class _ById(PlansRepository):
            pass

        class _ByBusinessKey(ProcessedWebhooksRepository):
            pass

        assert _ById.identity_field == "id"
        assert _ByBusinessKey.identity_field == "webhook_id"

    def test_a_business_key_that_also_keeps_an_id_says_why_and_how_to_fix(self) -> None:
        with pytest.raises(RepositoryMisconfiguredError) as caught:

            class _Repo(PostgresRepository[PlanDocument, PlanUpdate]):
                table = SubscriptionPlanRow
                document_model = PlanDocument
                update_model = PlanUpdate
                uses_object_id = True
                identity_field = "dodo_product_id"

        assert caught.value.message == (
            "subscription_plans is keyed by dodo_product_id and also has an id"
        )
        assert caught.value.why == "a row has one identity; a second one drifts from the first"
        assert caught.value.fix == "make dodo_product_id the primary key and drop the id column"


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

    def test_ascending_orders_a_never_null_column_plainly_and_a_nullable_one_nulls_first(
        self,
    ) -> None:
        plain, nullable = notification_repository._order_by([("created_at", 1), ("read_at", 1)])

        assert str(plain.compile(dialect=postgresql.dialect())) == "notifications.created_at ASC"
        assert str(nullable.compile(dialect=postgresql.dialect())) == (
            "notifications.read_at ASC NULLS FIRST"
        )
