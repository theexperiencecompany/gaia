"""The billing repositories' named finders and writes, on real Postgres."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser, await_lock_wait

from app.constants.payments import CLAIMED_STATUS
from app.db.repositories.checkout_sessions import CheckoutSessionsRepository
from app.db.repositories.plans import PlansRepository
from app.db.repositories.processed_webhooks import ProcessedWebhooksRepository
from app.db.repositories.subscriptions import SubscriptionsRepository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.payment_models import (
    CheckoutSessionDocument,
    PlanDocument,
    PlanDuration,
    PlanTier,
    ProcessedWebhookUpdate,
    Seller,
    SubscriptionDocument,
    SubscriptionStatus,
    SubscriptionUpdate,
)
from app.models.webhook_models import WebhookProcessingStatus
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

EVENT_AT = datetime(2026, 5, 1, tzinfo=UTC)
subscriptions = SubscriptionsRepository()
webhooks = ProcessedWebhooksRepository()
plans = PlansRepository()
sessions = CheckoutSessionsRepository()


def _sub(user_id: str, dodo_id: str, **overrides: object) -> SubscriptionDocument:
    fields: dict[str, object] = {
        "dodo_subscription_id": dodo_id,
        "user_id": user_id,
        "product_id": "pdt_pro",
        "status": "active",
        "created_at": datetime.now(UTC),
    }
    return SubscriptionDocument.model_validate({**fields, **overrides})


def _plan(name: str, amount: int, **overrides: object) -> PlanDocument:
    now = datetime.now(UTC)
    fields: dict[str, object] = {
        "name": name,
        "plan_type": PlanTier.PRO,
        "amount": amount,
        "currency": "USD",
        "duration": PlanDuration.MONTHLY,
        "created_at": now,
        "updated_at": now,
    }
    return PlanDocument.model_validate({**fields, **overrides})


class TestSubscriptions:
    async def test_get_by_seller_id(self, make_user: MakeUser) -> None:
        user = await make_user(new_object_id())
        created = await subscriptions.create(_sub(user, "sub_x"))

        assert await subscriptions.get_by_seller_id(Seller.DODO, "sub_x") == created
        assert await subscriptions.get_by_seller_id(Seller.DODO, "missing") is None

    async def test_the_active_finders_ignore_other_statuses_and_other_users(
        self, make_user: MakeUser
    ) -> None:
        user = await make_user(new_object_id())
        other = await make_user(new_object_id())
        await subscriptions.create(_sub(user, "old", created_at=datetime(2026, 1, 1, tzinfo=UTC)))
        await subscriptions.create(_sub(user, "new", created_at=datetime(2026, 2, 1, tzinfo=UTC)))
        await subscriptions.create(_sub(user, "gone", status="cancelled"))
        await subscriptions.create(_sub(other, "theirs", status="expired"))

        active = await subscriptions.get_active_for_user(user)

        assert active is not None and active.dodo_subscription_id == "new"
        assert await subscriptions.get_active_for_user(other) is None
        assert await subscriptions.active_user_ids() == [user]

    async def test_the_active_finder_can_look_at_one_seller(self, make_user: MakeUser) -> None:
        user = await make_user(new_object_id())
        apple = {"dodo_subscription_id": None, "apple_original_transaction_id": "2001"}
        await subscriptions.create(_sub(user, "web", created_at=datetime(2026, 1, 1, tzinfo=UTC)))
        await subscriptions.create(
            _sub(user, "", created_at=datetime(2026, 2, 1, tzinfo=UTC), **apple)
        )

        for seller, sold in ((Seller.DODO, "web"), (Seller.APPLE, "2001")):
            active = await subscriptions.get_active_for_user(user, seller=seller)
            assert active is not None and active.seller_id == sold
        newest = await subscriptions.get_active_for_user(user)
        assert newest is not None and newest.seller is Seller.APPLE

    @pytest.mark.parametrize("ids", [{}, {"dodo": "sub_1", "apple": "2001"}, {"dodo": ""}])
    def test_a_subscription_is_sold_by_exactly_one_seller(self, ids: dict[str, str]) -> None:
        with pytest.raises(ValidationError):
            SubscriptionDocument(
                user_id="u",
                dodo_subscription_id=ids.get("dodo"),
                apple_original_transaction_id=ids.get("apple"),
            )

    async def test_latest_and_history_never_include_another_users_subscriptions(
        self, make_user: MakeUser
    ) -> None:
        user, other = await make_user(new_object_id()), await make_user(new_object_id())
        await subscriptions.create(_sub(user, "mine", created_at=datetime(2026, 1, 1, tzinfo=UTC)))
        await subscriptions.create(
            _sub(other, "theirs", created_at=datetime(2026, 2, 1, tzinfo=UTC))
        )

        latest = await subscriptions.get_active_for_user(user)

        assert latest is not None and latest.dodo_subscription_id == "mine"
        assert [s.dodo_subscription_id for s in await subscriptions.list_for_user(user)] == ["mine"]

    async def test_list_for_user_is_every_status_newest_first(self, make_user: MakeUser) -> None:
        user = await make_user(new_object_id())
        await subscriptions.create(_sub(user, "a", created_at=datetime(2026, 1, 1, tzinfo=UTC)))
        await subscriptions.create(
            _sub(user, "b", status="expired", created_at=datetime(2026, 3, 1, tzinfo=UTC))
        )

        listed = await subscriptions.list_for_user(user)

        assert [s.dodo_subscription_id for s in listed] == ["b", "a"]

    async def test_delete_all_scopes_to_the_user(self, make_user: MakeUser) -> None:
        lapsed = await make_user(new_object_id())
        keeper = await make_user(new_object_id())
        await subscriptions.create(_sub(lapsed, "s1", status="cancelled"))
        await subscriptions.create(_sub(lapsed, "s2"))
        await subscriptions.create(_sub(keeper, "s3"))

        assert await subscriptions.delete_all_for_user(lapsed) == 2
        assert await subscriptions.get_by_seller_id(Seller.DODO, "s3") is not None

    async def test_get_latest_for_user_takes_the_newest_in_any_status(
        self, make_user: MakeUser
    ) -> None:
        user = await make_user(new_object_id())
        other = await make_user(new_object_id())
        await subscriptions.create(
            _sub(user, "old-active", created_at=datetime(2026, 1, 1, tzinfo=UTC))
        )
        await subscriptions.create(
            _sub(user, "new-held", status="on_hold", created_at=datetime(2026, 2, 1, tzinfo=UTC))
        )
        await subscriptions.create(
            _sub(other, "other-newest", created_at=datetime(2026, 3, 1, tzinfo=UTC))
        )

        latest = await subscriptions.get_latest_for_user(user)

        assert latest is not None and latest.dodo_subscription_id == "new-held"
        assert latest.status == SubscriptionStatus.ON_HOLD
        assert await subscriptions.get_latest_for_user(new_object_id()) is None

    async def test_apply_update_by_seller_id_writes_only_the_set_fields(
        self, make_user: MakeUser
    ) -> None:
        user = await make_user(new_object_id())
        created = await subscriptions.create(
            _sub(user, "s", next_billing_date=datetime(2026, 6, 1, tzinfo=UTC))
        )

        applied = await subscriptions.apply_update_by_seller_id(
            Seller.DODO,
            "s",
            SubscriptionUpdate(status=SubscriptionStatus.CANCELLED),
            if_not_newer_than=EVENT_AT,
        )

        stored = await subscriptions.get_by_seller_id(Seller.DODO, "s")
        assert applied is True
        assert stored is not None
        assert (stored.status, stored.next_billing_date) == (
            "cancelled",
            datetime(2026, 6, 1, tzinfo=UTC),
        )
        assert stored.updated_at is not None and created.updated_at is not None
        assert stored.updated_at >= created.updated_at

    async def test_apply_update_by_seller_id_reports_a_missing_row_or_an_empty_update(
        self, make_user: MakeUser
    ) -> None:
        user = await make_user(new_object_id())
        await subscriptions.create(_sub(user, "s"))

        assert (
            await subscriptions.apply_update_by_seller_id(
                Seller.DODO,
                "missing",
                SubscriptionUpdate(status=SubscriptionStatus.EXPIRED),
                if_not_newer_than=EVENT_AT,
            )
            is False
        )
        assert (
            await subscriptions.apply_update_by_seller_id(
                Seller.DODO, "s", SubscriptionUpdate(), if_not_newer_than=EVENT_AT
            )
            is False
        )

    async def test_apply_update_by_seller_id_refuses_a_row_carrying_a_newer_event(
        self, make_user: MakeUser
    ) -> None:
        """The guard is part of the UPDATE, not a check the caller is trusted to repeat."""
        user = await make_user(new_object_id())
        await subscriptions.create(_sub(user, "s", status="expired", last_event_at=EVENT_AT))
        older = EVENT_AT - timedelta(days=1)

        refused = await subscriptions.apply_update_by_seller_id(
            Seller.DODO,
            "s",
            SubscriptionUpdate(status=SubscriptionStatus.ACTIVE, last_event_at=older),
            if_not_newer_than=older,
        )

        stored = await subscriptions.get_by_seller_id(Seller.DODO, "s")
        assert refused is False
        assert stored is not None and stored.status == "expired"

    async def test_apply_update_by_seller_id_accepts_an_event_as_new_as_the_stored_one(
        self, make_user: MakeUser
    ) -> None:
        user = await make_user(new_object_id())
        await subscriptions.create(_sub(user, "s", status="expired", last_event_at=EVENT_AT))

        applied = await subscriptions.apply_update_by_seller_id(
            Seller.DODO,
            "s",
            SubscriptionUpdate(status=SubscriptionStatus.ACTIVE, last_event_at=EVENT_AT),
            if_not_newer_than=EVENT_AT,
        )

        stored = await subscriptions.get_by_seller_id(Seller.DODO, "s")
        assert applied is True
        assert stored is not None and stored.status == "active"

    async def test_every_dodo_field_the_reducer_keeps_round_trips(
        self, make_user: MakeUser
    ) -> None:
        user = await make_user(new_object_id())
        created = await subscriptions.create(
            _sub(
                user,
                "s",
                quantity=2,
                currency="INR",
                payment_frequency_interval="Month",
                payment_frequency_count=1,
                subscription_period_interval="Year",
                subscription_period_count=10,
                recurring_pre_tax_amount=57284,
                next_billing_date=datetime(2026, 3, 1, tzinfo=UTC),
                discount_id="dis_launch",
            )
        )

        assert created.discount_id == "dis_launch"
        assert await subscriptions.get_by_seller_id(Seller.DODO, "s") == created

    def test_a_status_outside_the_enum_is_refused_before_it_reaches_the_table(self) -> None:
        with pytest.raises(ValidationError, match="status"):
            _sub(new_object_id(), "s", status="zqvshm")


class TestProcessedWebhooks:
    async def test_a_delivery_is_claimed_exactly_once(self) -> None:
        assert await webhooks.claim("wh1", event_type="payment.succeeded") is True
        assert await webhooks.claim("wh1", event_type="payment.succeeded") is False
        assert await webhooks.claim("other", event_type="payment.succeeded") is True
        assert await webhooks.count() == 2

    async def test_racing_claims_admit_one(self) -> None:
        outcomes = await asyncio.gather(*(webhooks.claim("race", event_type="e") for _ in range(5)))

        assert sorted(outcomes) == [False, False, False, False, True]
        assert await webhooks.count() == 1

    async def test_a_claim_waits_for_a_racing_unit_and_wins_when_it_rolls_back(
        self, pg_engine: AsyncEngine
    ) -> None:
        holding = asyncio.Event()
        rolled_back = asyncio.Event()

        @unit_of_work
        async def first_delivery() -> None:
            uow = current_unit()
            assert await webhooks.claim("contended", event_type="e") is True
            holding.set()
            await await_lock_wait(pg_engine)
            uow.discard()
            rolled_back.set()

        first = asyncio.create_task(first_delivery())
        await holding.wait()
        second = await webhooks.claim("contended", event_type="e")
        await first

        assert rolled_back.is_set()
        assert second is True

    async def test_the_outcome_is_written_onto_the_claim(self, pg_engine: AsyncEngine) -> None:
        await webhooks.claim("wh2", event_type="subscription.active")
        claimed = await webhooks.get("wh2")
        assert claimed is not None and claimed.status == CLAIMED_STATUS

        await webhooks.record_outcome(
            "wh2",
            ProcessedWebhookUpdate(
                status=WebhookProcessingStatus.PROCESSED,
                message="ok",
                payment_id="pay1",
                subscription_id="sub1",
            ),
        )

        async with pg_engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT event_type, status, payment_id, subscription_id, processed_at "
                        "FROM processed_webhooks WHERE webhook_id = 'wh2'"
                    )
                )
            ).one()
        assert tuple(row[:4]) == ("subscription.active", "processed", "pay1", "sub1")
        assert row[4] is not None

    async def test_the_billing_record_is_written_onto_the_claim(
        self, pg_engine: AsyncEngine, make_user: MakeUser
    ) -> None:
        user = await make_user(new_object_id())
        await webhooks.claim("wh_bill", event_type="payment.failed")

        await webhooks.record_outcome(
            "wh_bill",
            ProcessedWebhookUpdate(
                status=WebhookProcessingStatus.PROCESSED,
                user_id=user,
                amount_minor=299_900,
                currency="INR",
                error_code="CARD_DECLINED",
                occurred_at=EVENT_AT,
            ),
        )

        async with pg_engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT user_id, amount_minor, currency, error_code, occurred_at "
                        "FROM processed_webhooks WHERE webhook_id = 'wh_bill'"
                    )
                )
            ).one()
        assert tuple(row) == (user, 299_900, "INR", "CARD_DECLINED", EVENT_AT)

    async def test_a_payer_with_no_account_is_recorded_without_one(
        self, pg_engine: AsyncEngine
    ) -> None:
        await webhooks.claim("wh_ghost", event_type="payment.succeeded")

        await webhooks.record_outcome(
            "wh_ghost",
            ProcessedWebhookUpdate(
                status=WebhookProcessingStatus.PROCESSED,
                user_id=new_object_id(),
                amount_minor=100,
            ),
        )

        async with pg_engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT status, user_id, amount_minor FROM processed_webhooks "
                        "WHERE webhook_id = 'wh_ghost'"
                    )
                )
            ).one()
        assert tuple(row) == ("processed", None, 100)

    async def test_deleting_the_account_keeps_the_claim(
        self, pg_engine: AsyncEngine, make_user: MakeUser
    ) -> None:
        user = await make_user(new_object_id())
        await webhooks.claim("wh_kept", event_type="payment.succeeded")
        await webhooks.record_outcome(
            "wh_kept",
            ProcessedWebhookUpdate(status=WebhookProcessingStatus.PROCESSED, user_id=user),
        )

        async with pg_engine.begin() as connection:
            await connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": user})

        async with pg_engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT status, user_id FROM processed_webhooks WHERE webhook_id = 'wh_kept'"
                    )
                )
            ).one()
        assert tuple(row) == ("processed", None)


class TestPlans:
    async def test_list_plans_is_cheapest_first_and_active_only_by_default(self) -> None:
        await plans.create(_plan("B", 2000))
        await plans.create(_plan("A", 1000))
        await plans.create(_plan("Off", 500, is_active=False))

        assert [p.amount for p in await plans.list_plans()] == [1000, 2000]
        assert [p.amount for p in await plans.list_plans(active_only=False)] == [500, 1000, 2000]

    async def test_get_by_name_and_duration(self) -> None:
        monthly = await plans.create(_plan("Pro", 3000))
        yearly = await plans.create(_plan("Pro", 30000, duration=PlanDuration.YEARLY))

        assert await plans.get_by_name_and_duration("Pro", PlanDuration.MONTHLY) == monthly
        assert await plans.get_by_name_and_duration("Pro", PlanDuration.YEARLY) == yearly
        assert await plans.get_by_name_and_duration("Team", PlanDuration.MONTHLY) is None

    async def test_get_by_name_and_duration_skips_a_retired_product(self) -> None:
        await plans.create(_plan("Pro", 2000, dodo_product_id="pdt_old", is_active=False))
        assert await plans.get_by_name_and_duration("Pro", PlanDuration.MONTHLY) is None

        on_sale = await plans.create(_plan("Pro", 3000, dodo_product_id="pdt_new"))
        assert await plans.get_by_name_and_duration("Pro", PlanDuration.MONTHLY) == on_sale

    async def test_get_pro_by_product_id_finds_plans_on_sale_and_retired(self) -> None:
        on_sale = await plans.create(_plan("Pro", 3000, dodo_product_id="pdt_new"))
        retired = await plans.create(
            _plan("Pro", 2000, dodo_product_id="pdt_old", is_active=False)
        )
        await plans.create(
            _plan("Team", 9000, dodo_product_id="pdt_team", plan_type=PlanTier.ENTERPRISE)
        )
        await plans.create(_plan("Unlisted", 9000))

        assert await plans.get_pro_by_product_id("pdt_new") == on_sale
        assert await plans.get_pro_by_product_id("pdt_old") == retired
        assert await plans.get_pro_by_product_id("pdt_team") is None
        assert await plans.get_pro_by_product_id("pdt_other") is None
        assert await plans.get_pro_by_product_id("") is None


class TestCheckoutSessions:
    async def test_list_recent_for_user_is_newest_first_and_bounded(
        self, make_user: MakeUser
    ) -> None:
        user = await make_user(new_object_id())
        base = datetime(2026, 1, 1, tzinfo=UTC)
        for day in range(4):
            await sessions.create(
                CheckoutSessionDocument(
                    user_id=user, session_id=f"cks_{day}", created_at=base + timedelta(days=day)
                )
            )

        recent = await sessions.list_recent_for_user(user, limit=2)

        assert [s.session_id for s in recent] == ["cks_3", "cks_2"]
