"""apply_subscription_event — the one writer of subscription state.

Every source of a subscription change (the Dodo webhooks, the user-initiated
cancel, payment verification's reconciliation) lands here, so the rules
below are asserted through those public entry points rather than against any
one handler: ordering, idempotency, recovery, and the scheduled cancel that
must never downgrade early.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from unittest.mock import AsyncMock, MagicMock, call, patch

from dodopayments.types import Subscription
import pytest

from app.constants.log_tags import LogTag
from app.constants.payments import SubscriptionWorkflowSync
from app.db.repositories.errors import RepositoryError
from app.db.unit_of_work import AfterCommitError
from app.models.outbox_models import (
    InboxDeskProvision,
    PaidPersonSync,
    SubscriptionAutomationSync,
    SubscriptionWelcomeEmail,
)
from app.models.payment_models import Seller, SubscriptionDocument
from app.models.subscription_snapshot import SubscriptionSnapshot
from app.models.webhook_models import DodoSubscriptionData
from app.services.payments.dodo_snapshot import dodo_snapshot
from app.services.payments.payment_service import DodoPaymentService
from app.services.payments.subscription_events import (
    DESIRED_STATE,
    SubscriptionEvent,
    SubscriptionEventKind,
    SubscriptionEventOutcome,
    SubscriptionEventResult,
    apply_subscription_event,
    resolve_subscription_owner,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.billing import (
    SubscriptionActivated,
    SubscriptionCancelled,
    SubscriptionExpired,
    SubscriptionLapsed,
    SubscriptionRenewed,
)
from tests.helpers import captured_wide_event
from tests.unit.services.conftest import (
    FAKE_EMAIL,
    FAKE_USER_ID,
    SUBSCRIPTION_DATA_PAYLOAD,
    OwedEffects,
    _make_webhook_event,
)

pytestmark = pytest.mark.usefixtures(
    "mock_processed_webhook_repository",
    "owed",
)

SERVICE_MODULE = "app.services.payments.payment_service"

OWED_WELCOME = SubscriptionWelcomeEmail(user_id=FAKE_USER_ID, subscription_id="sub_xyz789")
OWED_PAUSE = SubscriptionAutomationSync(user_id=FAKE_USER_ID, sync=SubscriptionWorkflowSync.PAUSE)
OWED_RESUME = SubscriptionAutomationSync(user_id=FAKE_USER_ID, sync=SubscriptionWorkflowSync.RESUME)
OWED_RESUME_PAUSED = SubscriptionAutomationSync(
    user_id=FAKE_USER_ID, sync=SubscriptionWorkflowSync.RESUME_PAUSED
)
OWED_INBOX_DESK = InboxDeskProvision(user_id=FAKE_USER_ID)
OWED_PAID_PERSON = PaidPersonSync(user_id=FAKE_USER_ID, subscription_id="sub_xyz789")

RECOVERED_AT = "2025-03-01T00:00:00Z"
BEFORE_RECOVERY = "2025-02-28T00:00:00Z"


def _row(**overrides: Any) -> SubscriptionDocument:
    base: dict[str, Any] = {
        "id": "64b64b64b64b64b64b64b64b",
        "dodo_subscription_id": SUBSCRIPTION_DATA_PAYLOAD["subscription_id"],
        "user_id": FAKE_USER_ID,
        "customer_id": SUBSCRIPTION_DATA_PAYLOAD["customer"]["customer_id"],
        "product_id": SUBSCRIPTION_DATA_PAYLOAD["product_id"],
        "status": "active",
        "quantity": 1,
        "recurring_pre_tax_amount": 999,
        "next_billing_date": SUBSCRIPTION_DATA_PAYLOAD["next_billing_date"],
        "previous_billing_date": SUBSCRIPTION_DATA_PAYLOAD["previous_billing_date"],
        "cancel_at_next_billing_date": False,
        "last_event_at": datetime.fromisoformat(RECOVERED_AT),
    }
    base.update(overrides)
    return SubscriptionDocument.model_validate(base)


def _event(event_type: str, timestamp: str, **data_overrides: Any) -> dict[str, Any]:
    event = _make_webhook_event(event_type, {**SUBSCRIPTION_DATA_PAYLOAD, **data_overrides})
    event["timestamp"] = timestamp
    return event


def _written_fields(repo: MagicMock) -> dict[str, Any]:
    return repo.apply_update_by_seller_id.await_args.args[2].model_dump(exclude_unset=True)


@pytest.mark.unit
class TestOrdering:
    async def test_an_event_older_than_the_rows_last_change_is_a_no_op(
        self, webhook_service, mock_webhook_subscription_repository, mock_track_subscription
    ) -> None:
        """A delayed on_hold landing after the active that recovered it must not put a paying user back on hold."""
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(last_event_at=datetime.fromisoformat(RECOVERED_AT))
        )

        async with captured_wide_event() as wide:
            result = await webhook_service.process_webhook(
                _event("subscription.on_hold", BEFORE_RECOVERY), "wh_late_hold"
            )

        assert (result.status, result.message) == ("ignored", "Stale event")
        mock_webhook_subscription_repository.apply_update_by_seller_id.assert_not_awaited()
        mock_track_subscription.assert_not_called()
        assert wide["warnings"] == [
            {
                "msg": f"{LogTag.PAYMENT} Stale subscription event ignored",
                "event_kind": "on_hold",
                "subscription_id": SUBSCRIPTION_DATA_PAYLOAD["subscription_id"],
                "event_at": BEFORE_RECOVERY,
                "row_last_event_at": RECOVERED_AT,
            }
        ]


@pytest.mark.unit
class TestIdempotency:
    async def test_replaying_the_current_state_moves_only_the_clock_and_fires_no_analytics(
        self, webhook_service, mock_webhook_subscription_repository, mock_track_subscription
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(return_value=_row())

        result = await webhook_service.process_webhook(
            _event("subscription.active", "2025-03-02T00:00:00Z"), "wh_active_replay"
        )

        assert result.status == "processed"
        update = mock_webhook_subscription_repository.apply_update_by_seller_id.await_args
        replayed_at = datetime(2025, 3, 2, tzinfo=UTC)
        assert _written_fields(mock_webhook_subscription_repository) == {
            "last_event_at": replayed_at
        }
        assert update.args[:2] == (Seller.DODO, SUBSCRIPTION_DATA_PAYLOAD["subscription_id"])
        assert update.kwargs == {"if_not_newer_than": replayed_at}
        mock_webhook_subscription_repository.create_if_absent.assert_not_awaited()
        mock_track_subscription.assert_not_called()

    async def test_an_activation_another_report_just_wrote_is_read_again_and_accepted(
        self, webhook_service, mock_webhook_subscription_repository, mock_track_subscription
    ) -> None:
        """The webhook and the buyer's own confirmation arrive together: the one that loses the insert reads the winner's row."""
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            side_effect=[None, _row()]
        )
        mock_webhook_subscription_repository.create_if_absent = AsyncMock(return_value=None)

        result = await webhook_service.process_webhook(
            _event("subscription.active", "2025-03-02T00:00:00Z"), "wh_active_second"
        )

        assert (result.status, result.message) == (
            "processed",
            "Subscription already in this state",
        )
        reads = mock_webhook_subscription_repository.get_by_seller_id.await_args_list
        subscription_id = SUBSCRIPTION_DATA_PAYLOAD["subscription_id"]
        assert reads == [call(Seller.DODO, subscription_id, lock=True)] * 2
        mock_track_subscription.assert_not_called()

    async def test_a_scheduled_cancel_already_recorded_is_not_captured_twice(
        self, webhook_service, mock_webhook_subscription_repository, mock_track_subscription
    ) -> None:
        """The user's own cancel and Dodo's subsequent subscription.cancelled must not double-count as two cancellations."""
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(cancel_at_next_billing_date=True)
        )

        await webhook_service.process_webhook(
            _event(
                "subscription.cancelled", "2025-03-02T00:00:00Z", cancel_at_next_billing_date=True
            ),
            "wh_cancel_replay",
        )

        assert _written_fields(mock_webhook_subscription_repository) == {
            "last_event_at": datetime(2025, 3, 2, tzinfo=UTC)
        }
        mock_track_subscription.assert_not_called()


@pytest.mark.unit
class TestRecovery:
    @pytest.mark.parametrize("lapsed_status", ["on_hold", "failed", "expired", "cancelled"])
    async def test_active_after_a_lapse_writes_status_and_billing_dates_and_captures_once(
        self,
        lapsed_status: str,
        webhook_service,
        mock_webhook_subscription_repository,
        mock_track_subscription,
    ) -> None:
        """Recovery used to restore workflows and drop the cache but never write status back, so get_active_for_user kept reading FREE."""
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(
                status=lapsed_status,
                next_billing_date="2025-01-01T00:00:00Z",
                previous_billing_date="2024-12-01T00:00:00Z",
                last_event_at=datetime.fromisoformat(BEFORE_RECOVERY),
            )
        )

        result = await webhook_service.process_webhook(
            _event("subscription.active", RECOVERED_AT), "wh_recover"
        )

        assert result.status == "processed"
        written = _written_fields(mock_webhook_subscription_repository)
        assert written["status"] == "active"
        assert written["next_billing_date"] == datetime.fromisoformat(
            SUBSCRIPTION_DATA_PAYLOAD["next_billing_date"]
        )
        assert written["previous_billing_date"] == datetime.fromisoformat(
            SUBSCRIPTION_DATA_PAYLOAD["previous_billing_date"]
        )
        assert written["last_event_at"] == datetime.fromisoformat(RECOVERED_AT)
        mock_track_subscription.assert_called_once()
        assert mock_track_subscription.call_args.args[0] == UserId(FAKE_USER_ID)
        assert isinstance(mock_track_subscription.call_args.args[1], SubscriptionActivated)


def _dodo_subscription(status: str) -> Subscription:
    return Subscription.model_validate(
        {
            "subscription_id": SUBSCRIPTION_DATA_PAYLOAD["subscription_id"],
            "product_id": SUBSCRIPTION_DATA_PAYLOAD["product_id"],
            "status": status,
            "quantity": 1,
            "currency": "USD",
            "recurring_pre_tax_amount": 999,
            "payment_frequency_count": 1,
            "payment_frequency_interval": "Month",
            "subscription_period_count": 1,
            "subscription_period_interval": "Month",
            "next_billing_date": datetime(2025, 2, 1, tzinfo=UTC),
            "previous_billing_date": datetime(2025, 1, 1, tzinfo=UTC),
            "created_at": datetime(2025, 1, 1, tzinfo=UTC),
            "cancelled_at": datetime(2025, 1, 15, tzinfo=UTC),
            "metadata": {"user_id": FAKE_USER_ID},
            "customer": {"customer_id": "cus_1", "email": FAKE_EMAIL, "name": "Alice"},
            "billing": {"country": "US"},
            "addons": [],
            "meters": [],
            "cancel_at_next_billing_date": True,
            "on_demand": False,
            "tax_inclusive": False,
            "trial_period_days": 0,
        }
    )


@pytest.mark.unit
class TestScheduledCancelNeverDowngradesEarly:
    @pytest.mark.parametrize("dodo_status", ["active", "cancelled"])
    async def test_the_users_own_cancel_keeps_the_status_until_expiry(
        self,
        dodo_status: str,
        mock_webhook_subscription_repository,
        mock_track_subscription,
    ) -> None:
        """cancel_subscription must agree with the webhook path (Pro until subscription.expired), not downgrade early depending on which path ran first."""
        service = DodoPaymentService()
        service.client = MagicMock()
        service.client.subscriptions.update.return_value = _dodo_subscription(dodo_status)
        row = _row(last_event_at=None)
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(return_value=row)

        with (
            patch(f"{SERVICE_MODULE}.subscription_repository") as service_repo,
            patch.object(service, "get_user_subscription_status", new_callable=AsyncMock),
        ):
            service_repo.get_active_for_user = AsyncMock(return_value=row)
            service_repo.get_latest_for_user = AsyncMock(return_value=row)
            await service.cancel_subscription(FAKE_USER_ID)

        written = _written_fields(mock_webhook_subscription_repository)
        assert "status" not in written
        assert written["cancel_at_next_billing_date"] is True
        assert written["cancelled_at"] == datetime(2025, 1, 15, tzinfo=UTC)
        # One cancellation, captured where it was recorded — the webhook that
        # follows finds the state already written (see TestIdempotency).
        mock_track_subscription.assert_called_once()
        assert isinstance(mock_track_subscription.call_args.args[1], SubscriptionCancelled)


# ============================================================================
# The reducer directly: what each transition writes and fires
# ============================================================================

EVENTS_MODULE = "app.services.payments.subscription_events"
NOW = datetime(2025, 3, 2, tzinfo=UTC)


def _sub_data(**overrides: Any) -> SubscriptionSnapshot:
    return dodo_snapshot(
        DodoSubscriptionData.model_validate({**SUBSCRIPTION_DATA_PAYLOAD, **overrides})
    )


def _apply(kind: SubscriptionEventKind, **overrides: Any):
    return apply_subscription_event(
        SubscriptionEvent(kind=kind, occurred_at=NOW, data=_sub_data(**overrides))
    )


@pytest.mark.unit
class TestActivationCreatesTheRow:
    @pytest.fixture(autouse=True)
    def _no_row(self, mock_webhook_subscription_repository) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(return_value=None)

    async def test_writes_every_dodo_field_onto_the_new_row(
        self,
        mock_webhook_subscription_repository,
        mock_webhook_user_repository,
        owed,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
    ) -> None:
        result = await _apply(SubscriptionEventKind.ACTIVATED)

        created = mock_webhook_subscription_repository.create_if_absent.await_args.args[0]
        assert created.dodo_subscription_id == "sub_xyz789"
        assert created.user_id == FAKE_USER_ID
        assert created.customer_id == "cust_001"
        assert created.product_id == "prod_abc123"
        assert created.status == "active"
        assert created.quantity == 1
        assert created.currency == "USD"
        assert created.recurring_pre_tax_amount == 999
        assert created.payment_frequency_count == 1
        assert created.payment_frequency_interval == "month"
        assert created.subscription_period_count == 1
        assert created.subscription_period_interval == "month"
        assert created.next_billing_date == datetime(2025, 2, 1, tzinfo=UTC)
        assert created.previous_billing_date == datetime(2025, 1, 1, tzinfo=UTC)
        assert created.last_event_at == NOW
        # One UTC-aware instant on both timestamps, never a naive local one.
        assert created.created_at is not None
        assert created.created_at.utcoffset() == timedelta(0)
        assert created.updated_at == created.created_at
        assert result == SubscriptionEventResult(SubscriptionEventOutcome.CREATED, FAKE_USER_ID)

    async def test_captures_the_priced_pro_plan_in_dollars_once_and_welcomes_the_user(
        self,
        mock_webhook_subscription_repository,
        mock_webhook_user_repository,
        owed,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
    ) -> None:
        await _apply(SubscriptionEventKind.ACTIVATED)

        mock_track_subscription.assert_called_once_with(
            UserId(FAKE_USER_ID),
            SubscriptionActivated(
                seller="dodo",
                subscription_id="sub_xyz789",
                plan_name="Pro",
                product_id="prod_abc123",
                billing_interval="month",
                amount=9.99,
                currency="USD",
                amount_charged_pre_tax=9.99,
                currency_charged="USD",
            ),
        )
        assert owed.payloads.count(OWED_WELCOME) == 1
        mock_subscription_plan_cache_drop.assert_awaited_once_with(FAKE_USER_ID)
        assert owed.payloads.count(OWED_RESUME) == 1

    async def test_a_first_subscription_resumes_the_reminders_the_paywall_paused(
        self,
        mock_webhook_subscription_repository,
        mock_webhook_user_repository,
        owed,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
    ) -> None:
        await _apply(SubscriptionEventKind.ACTIVATED)

        assert owed.payloads.count(OWED_RESUME_PAUSED) == 1

    async def test_a_new_subscriber_has_the_inbox_desk_queued(
        self,
        mock_webhook_user_repository,
        owed,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
    ) -> None:
        await _apply(SubscriptionEventKind.ACTIVATED)

        assert owed.payloads.count(OWED_INBOX_DESK) == 1

    async def test_a_fully_discounted_subscription_reports_zero_not_nothing(
        self,
        mock_webhook_subscription_repository,
        mock_webhook_user_repository,
        owed,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
    ) -> None:
        """Regression: a 100%-discount subscriber's 0 was dropped, so revenue sums lost them."""
        await _apply(SubscriptionEventKind.ACTIVATED, recurring_pre_tax_amount=0)

        event = mock_track_subscription.call_args.args[1]
        assert event.amount == 0
        assert event.amount_charged_pre_tax == 0

    async def test_a_localised_subscription_reports_its_own_currency(
        self,
        mock_webhook_subscription_repository,
        mock_webhook_user_repository,
        owed,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
    ) -> None:
        await _apply(
            SubscriptionEventKind.ACTIVATED, recurring_pre_tax_amount=57284, currency="ZAR"
        )

        event = mock_track_subscription.call_args.args[1]
        assert (event.amount, event.currency) == (572.84, "ZAR")
        assert (event.amount_charged_pre_tax, event.currency_charged) == (572.84, "ZAR")

    async def test_falls_back_to_the_customer_email_to_find_the_owner(
        self,
        mock_webhook_subscription_repository,
        mock_webhook_user_repository,
        owed,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
    ) -> None:
        result = await _apply(SubscriptionEventKind.ACTIVATED, metadata={"campaign": "spring"})

        mock_webhook_user_repository.get_by_email.assert_awaited_once_with(FAKE_EMAIL)
        assert result.user_id == FAKE_USER_ID

    async def test_a_subscription_belonging_to_nobody_is_not_written(
        self,
        mock_webhook_subscription_repository,
        mock_webhook_user_repository,
        mock_track_subscription,
    ) -> None:
        mock_webhook_user_repository.get_by_email = AsyncMock(return_value=None)

        async with captured_wide_event() as wide:
            result = await _apply(SubscriptionEventKind.ACTIVATED, metadata={})

        mock_webhook_subscription_repository.create_if_absent.assert_not_awaited()
        mock_track_subscription.assert_not_called()
        assert result == SubscriptionEventResult(SubscriptionEventOutcome.NO_OWNER, None)
        assert wide["errors"] == [
            {
                "msg": f"{LogTag.PAYMENT} User not found for subscription",
                "subscription_id": "sub_xyz789",
            }
        ]

    async def test_a_product_outside_the_catalogue_is_not_written(
        self,
        mock_webhook_subscription_repository,
        mock_webhook_plan_repository,
        mock_track_subscription,
        owed,
    ) -> None:
        """Any product sold on the Dodo account reaches this webhook; only a Pro plan grants Pro."""
        mock_webhook_plan_repository.get_pro_by_product_id.return_value = None

        async with captured_wide_event() as wide:
            result = await _apply(SubscriptionEventKind.ACTIVATED)

        mock_webhook_plan_repository.get_pro_by_product_id.assert_awaited_once_with("prod_abc123")
        mock_webhook_subscription_repository.create_if_absent.assert_not_awaited()
        mock_track_subscription.assert_not_called()
        assert owed.payloads == []
        assert result == SubscriptionEventResult(SubscriptionEventOutcome.UNKNOWN_PRODUCT, None)
        assert wide["errors"] == [
            {
                "msg": f"{LogTag.PAYMENT} Subscription is for a product outside the plan catalogue",
                "subscription_id": "sub_xyz789",
                "product_id": "prod_abc123",
            }
        ]

    async def test_an_apple_purchase_is_not_looked_up_in_the_dodo_catalogue(
        self,
        mock_webhook_subscription_repository,
        mock_webhook_plan_repository,
        mock_webhook_user_repository,
    ) -> None:
        mock_webhook_plan_repository.get_pro_by_product_id.return_value = None
        purchase = _sub_data().model_copy(update={"seller": Seller.APPLE})

        result = await apply_subscription_event(
            SubscriptionEvent(kind=SubscriptionEventKind.ACTIVATED, occurred_at=NOW, data=purchase)
        )

        created = mock_webhook_subscription_repository.create_if_absent.await_args.args[0]
        assert created.seller is Seller.APPLE
        assert result == SubscriptionEventResult(SubscriptionEventOutcome.CREATED, FAKE_USER_ID)

    async def test_a_lifecycle_event_never_creates_a_row(
        self, mock_webhook_subscription_repository, mock_track_subscription
    ) -> None:
        result = await _apply(SubscriptionEventKind.RENEWED)

        mock_webhook_subscription_repository.create_if_absent.assert_not_awaited()
        assert result == SubscriptionEventResult(SubscriptionEventOutcome.NO_ROW, None)


@pytest.mark.unit
class TestTransitionsDriveTheSideEffects:
    """Workflows follow the status: crossing into active restores them, leaving it pauses them, else they are untouched."""

    async def test_a_lapse_pauses_the_workflows_and_a_recovery_restores_them(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed,
    ) -> None:
        await _apply(SubscriptionEventKind.ON_HOLD)
        assert owed.payloads.count(OWED_PAUSE) == 1
        assert OWED_RESUME not in owed.payloads

        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(status="on_hold", last_event_at=None)
        )
        await _apply(SubscriptionEventKind.RENEWED)
        assert owed.payloads.count(OWED_RESUME) == 1
        assert owed.payloads.count(OWED_PAUSE) == 1

    async def test_a_failing_step_does_not_skip_the_lapse_pause_and_is_reported(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed,
    ) -> None:
        mock_subscription_plan_cache_drop.side_effect = ConnectionError("redis down")

        with pytest.raises(AfterCommitError) as raised:
            await _apply(SubscriptionEventKind.ON_HOLD)

        assert owed.payloads.count(OWED_PAUSE) == 1
        (steps,) = raised.value.exceptions
        assert isinstance(steps, ExceptionGroup)
        assert steps.message == "subscription side effects failed"
        assert [str(step) for step in steps.exceptions] == ["redis down"]

    async def test_a_failing_analytics_capture_does_not_skip_the_recovery_steps(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed,
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(status="on_hold", last_event_at=None)
        )
        mock_track_subscription.side_effect = RuntimeError("posthog down")

        with pytest.raises(AfterCommitError):
            await _apply(SubscriptionEventKind.RENEWED)

        assert owed.payloads.count(OWED_RESUME) == 1
        assert owed.payloads.count(OWED_RESUME_PAUSED) == 1
        assert owed.payloads.count(OWED_INBOX_DESK) == 1

    async def test_reminders_paused_for_the_subscription_resume_when_it_recovers(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed,
    ) -> None:
        await _apply(SubscriptionEventKind.ON_HOLD)
        assert OWED_RESUME_PAUSED not in owed.payloads

        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(status="on_hold", last_event_at=None)
        )
        await _apply(SubscriptionEventKind.RENEWED)
        assert owed.payloads.count(OWED_RESUME_PAUSED) == 1

    async def test_a_recovery_queues_the_inbox_desk(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed,
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(status="on_hold", last_event_at=None)
        )

        await _apply(SubscriptionEventKind.RENEWED)

        assert owed.payloads.count(OWED_INBOX_DESK) == 1

    async def test_an_existing_row_recovered_by_activation_is_not_welcomed_again(
        self,
        mock_webhook_subscription_repository,
        owed,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(status="failed", last_event_at=None)
        )

        result = await _apply(SubscriptionEventKind.ACTIVATED)

        assert result.outcome is SubscriptionEventOutcome.APPLIED
        assert OWED_WELCOME not in owed.payloads
        mock_subscription_plan_cache_drop.assert_awaited_once_with(FAKE_USER_ID)

    async def test_an_immediate_cancel_drops_the_status_pauses_and_captures(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed,
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(last_event_at=None)
        )

        await _apply(
            SubscriptionEventKind.CANCELLED,
            cancel_at_next_billing_date=False,
            cancelled_at="2025-03-02T00:00:00Z",
        )

        written = _written_fields(mock_webhook_subscription_repository)
        assert written["status"] == "cancelled"
        assert written["cancelled_at"] == datetime(2025, 3, 2, tzinfo=UTC)
        assert owed.payloads.count(OWED_PAUSE) == 1
        mock_track_subscription.assert_called_once_with(
            UserId(FAKE_USER_ID),
            SubscriptionCancelled(
                seller="dodo",
                subscription_id="sub_xyz789",
                product_id="prod_abc123",
                billing_interval="month",
            ),
        )

    async def test_a_scheduled_cancel_keeps_the_workflows_running(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed,
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(last_event_at=None)
        )

        await _apply(SubscriptionEventKind.CANCELLED, cancel_at_next_billing_date=True)

        written = _written_fields(mock_webhook_subscription_repository)
        assert "status" not in written
        assert written["cancel_at_next_billing_date"] is True
        assert OWED_PAUSE not in owed.payloads

    async def test_expiry_captures_and_pauses(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed,
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(last_event_at=None)
        )

        await _apply(SubscriptionEventKind.EXPIRED)

        assert _written_fields(mock_webhook_subscription_repository)["status"] == "expired"
        assert owed.payloads.count(OWED_PAUSE) == 1
        mock_track_subscription.assert_called_once_with(
            UserId(FAKE_USER_ID),
            SubscriptionExpired(
                seller="dodo",
                subscription_id="sub_xyz789",
                product_id="prod_abc123",
                billing_interval="month",
            ),
        )

    @pytest.mark.parametrize(
        ("kind", "status"),
        [(SubscriptionEventKind.FAILED, "failed"), (SubscriptionEventKind.ON_HOLD, "on_hold")],
    )
    async def test_a_lapse_names_the_plan_it_lost(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed,
        kind: SubscriptionEventKind,
        status: Literal["failed", "on_hold"],
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(last_event_at=None)
        )

        await _apply(kind)

        mock_track_subscription.assert_called_once_with(
            UserId(FAKE_USER_ID),
            SubscriptionLapsed(
                seller="dodo",
                subscription_id="sub_xyz789",
                status=status,
                product_id="prod_abc123",
                billing_interval="month",
            ),
        )

    async def test_a_withdrawn_cancel_owes_only_the_paid_state(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed: OwedEffects,
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id.return_value = _row(
            cancel_at_next_billing_date=True
        )

        result = await _apply(SubscriptionEventKind.CANCEL_WITHDRAWN)

        assert result.outcome is SubscriptionEventOutcome.APPLIED
        assert owed.payloads == [OWED_PAID_PERSON]
        mock_track_subscription.assert_not_called()

    async def test_a_plan_change_touches_neither_workflows_nor_analytics(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed,
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(product_id="prod_old", last_event_at=None)
        )

        await _apply(SubscriptionEventKind.PLAN_CHANGED)

        assert _written_fields(mock_webhook_subscription_repository) == {
            "product_id": "prod_abc123",
            "last_event_at": NOW,
        }
        mock_track_subscription.assert_not_called()
        assert OWED_PAUSE not in owed.payloads
        assert OWED_RESUME not in owed.payloads
        # The gate reads the tier off a cache; any write drops it.
        mock_subscription_plan_cache_drop.assert_awaited_once_with(FAKE_USER_ID)

    async def test_a_renewal_that_carries_a_discount_records_it(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed,
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(status="on_hold", last_event_at=None)
        )

        await _apply(SubscriptionEventKind.RENEWED, discount_id="disc_launch")

        written = _written_fields(mock_webhook_subscription_repository)
        assert written["discount_id"] == "disc_launch"

    async def test_a_renewal_that_omits_the_dates_leaves_the_stored_ones_alone(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed,
    ) -> None:
        """None in the update would be written as null over a good value."""
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(status="on_hold", last_event_at=None)
        )

        await _apply(
            SubscriptionEventKind.RENEWED, next_billing_date=None, previous_billing_date=None
        )

        written = _written_fields(mock_webhook_subscription_repository)
        assert written["status"] == "active"
        assert "next_billing_date" not in written
        assert "previous_billing_date" not in written


@pytest.mark.unit
class TestResolveSubscriptionOwner:
    async def test_metadata_user_id_wins_without_touching_the_user_repository(
        self, mock_webhook_user_repository
    ) -> None:
        owner = await resolve_subscription_owner(_sub_data())

        assert owner == FAKE_USER_ID
        mock_webhook_user_repository.get_by_email.assert_not_awaited()

    async def test_an_empty_stamped_owner_falls_back_to_the_customer_email(
        self, mock_webhook_user_repository
    ) -> None:
        owner = await resolve_subscription_owner(_sub_data(metadata={"user_id": ""}))

        assert owner == FAKE_USER_ID
        mock_webhook_user_repository.get_by_email.assert_awaited_once()

    async def test_an_unknown_customer_email_belongs_to_nobody(
        self, mock_webhook_user_repository
    ) -> None:
        mock_webhook_user_repository.get_by_email = AsyncMock(return_value=None)

        assert await resolve_subscription_owner(_sub_data(metadata={})) is None


@pytest.mark.unit
class TestDesiredState:
    """What each event kind says the row should now have — exact fields, since the repository writes them as one update."""

    def test_activation_and_renewal_carry_the_billing_dates(self) -> None:
        for kind in (SubscriptionEventKind.ACTIVATED, SubscriptionEventKind.RENEWED):
            desired = DESIRED_STATE[kind](_sub_data()).model_dump(exclude_unset=True)
            assert desired == {
                "status": "active",
                "customer_id": "cust_001",
                "next_billing_date": datetime(2025, 2, 1, tzinfo=UTC),
                "previous_billing_date": datetime(2025, 1, 1, tzinfo=UTC),
            }

    @pytest.mark.parametrize(
        ("flag", "cancelled_at"),
        [(False, None), (True, datetime(2025, 1, 15, tzinfo=UTC))],
    )
    def test_activation_and_renewal_say_whether_a_cancel_still_stands(
        self, flag: bool, cancelled_at: datetime | None
    ) -> None:
        for kind in (SubscriptionEventKind.ACTIVATED, SubscriptionEventKind.RENEWED):
            desired = DESIRED_STATE[kind](
                _sub_data(cancel_at_next_billing_date=flag, cancelled_at=cancelled_at)
            ).model_dump(exclude_unset=True)
            assert desired["cancel_at_next_billing_date"] is flag
            assert desired["cancelled_at"] == cancelled_at

    def test_a_withdrawn_cancel_clears_the_cancel_and_nothing_else(self) -> None:
        desired = DESIRED_STATE[SubscriptionEventKind.CANCEL_WITHDRAWN](_sub_data())
        assert desired.model_dump(exclude_unset=True) == {
            "cancel_at_next_billing_date": False,
            "cancelled_at": None,
            "customer_id": "cust_001",
        }

    def test_a_scheduled_cancel_records_the_flag_and_leaves_the_status_alone(self) -> None:
        desired = DESIRED_STATE[SubscriptionEventKind.CANCELLED](
            _sub_data(cancel_at_next_billing_date=True, cancelled_at="2025-01-15T00:00:00Z")
        )
        assert desired.model_dump(exclude_unset=True) == {
            "cancel_at_next_billing_date": True,
            "customer_id": "cust_001",
            "cancelled_at": datetime(2025, 1, 15, tzinfo=UTC),
            "next_billing_date": datetime(2025, 2, 1, tzinfo=UTC),
        }

    def test_an_immediate_cancel_drops_the_status_now(self) -> None:
        desired = DESIRED_STATE[SubscriptionEventKind.CANCELLED](
            _sub_data(cancel_at_next_billing_date=False, cancelled_at=None, next_billing_date=None)
        )
        assert desired.model_dump(exclude_unset=True) == {
            "cancel_at_next_billing_date": False,
            "customer_id": "cust_001",
            "status": "cancelled",
        }

    @pytest.mark.parametrize(
        ("kind", "status"),
        [
            (SubscriptionEventKind.EXPIRED, "expired"),
            (SubscriptionEventKind.FAILED, "failed"),
            (SubscriptionEventKind.ON_HOLD, "on_hold"),
        ],
    )
    def test_a_lapse_is_exactly_its_status(self, kind: SubscriptionEventKind, status: str) -> None:
        assert DESIRED_STATE[kind](_sub_data()).model_dump(exclude_unset=True) == {
            "status": status,
            "customer_id": "cust_001",
        }

    def test_a_plan_change_is_the_product_quantity_and_price(self) -> None:
        desired = DESIRED_STATE[SubscriptionEventKind.PLAN_CHANGED](
            _sub_data(product_id="prod_new", quantity=3, recurring_pre_tax_amount=4500)
        )
        assert desired.model_dump(exclude_unset=True) == {
            "product_id": "prod_new",
            "customer_id": "cust_001",
            "quantity": 3,
            "recurring_pre_tax_amount": 4500,
        }


@pytest.mark.unit
class TestResultsNameTheOwnerAndTheRow:
    """Every outcome hands back the owner the caller acts on, and every write targets the row that was read."""

    async def test_an_equal_timestamp_is_not_stale_and_the_result_names_the_owner(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
        owed,
    ) -> None:
        """Dodo can stamp two events in the same second; only strictly older ones are stale."""
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(status="on_hold", last_event_at=NOW)
        )

        result = await _apply(SubscriptionEventKind.RENEWED)

        assert result == SubscriptionEventResult(SubscriptionEventOutcome.APPLIED, FAKE_USER_ID)
        assert {
            c.args for c in mock_webhook_subscription_repository.get_by_seller_id.await_args_list
        } == {(Seller.DODO, "sub_xyz789")}
        seller, seller_id, update = (
            mock_webhook_subscription_repository.apply_update_by_seller_id.await_args.args
        )
        assert (seller, seller_id) == (Seller.DODO, "sub_xyz789")
        assert update.last_event_at == NOW
        mock_subscription_plan_cache_drop.assert_awaited_once_with(FAKE_USER_ID)
        assert owed.payloads.count(OWED_RESUME) == 1
        mock_track_subscription.assert_called_once_with(
            UserId(FAKE_USER_ID),
            SubscriptionRenewed(
                seller="dodo",
                subscription_id="sub_xyz789",
                product_id="prod_abc123",
                billing_interval="month",
                currency="USD",
                amount_charged_pre_tax=9.99,
                currency_charged="USD",
            ),
        )

    async def test_a_stale_event_still_names_the_owner(
        self, mock_webhook_subscription_repository, mock_track_subscription
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(last_event_at=NOW + timedelta(seconds=1))
        )

        result = await _apply(SubscriptionEventKind.ON_HOLD)

        assert result == SubscriptionEventResult(SubscriptionEventOutcome.STALE, FAKE_USER_ID)

    async def test_an_unchanged_event_still_names_the_owner(
        self, mock_webhook_subscription_repository, mock_track_subscription
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(last_event_at=None)
        )

        result = await _apply(SubscriptionEventKind.ACTIVATED)

        assert result == SubscriptionEventResult(SubscriptionEventOutcome.UNCHANGED, FAKE_USER_ID)

    async def test_a_missing_row_is_on_the_record_by_kind_and_id(
        self, mock_webhook_subscription_repository, mock_track_subscription
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(return_value=None)

        async with captured_wide_event() as wide:
            result = await _apply(SubscriptionEventKind.EXPIRED)

        assert result == SubscriptionEventResult(SubscriptionEventOutcome.NO_ROW, None)
        assert "errors" not in wide
        assert wide["payment"] == {
            "subscription_outcome": "no_row",
            "event_kind": "expired",
            "subscription_id": "sub_xyz789",
        }


@pytest.mark.unit
class TestTheWriteTimeStaleFence:
    """Fence the write on the event clock, not only the read.

    The row is a snapshot, so a second delivery can apply a newer event between
    that read and this write, and a write the fence refuses is stale too.
    """

    async def test_the_update_is_fenced_on_the_events_own_clock(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(return_value=_row())

        await _apply(SubscriptionEventKind.ON_HOLD)

        assert mock_webhook_subscription_repository.apply_update_by_seller_id.await_args.kwargs == {
            "if_not_newer_than": NOW
        }

    async def test_a_refused_write_is_stale_on_the_record_and_fires_nothing(
        self,
        mock_webhook_subscription_repository,
        mock_track_subscription,
        mock_subscription_plan_cache_drop,
    ) -> None:
        row_owner = "507f1f77bcf86cd799439022"
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(user_id=row_owner)
        )
        mock_webhook_subscription_repository.apply_update_by_seller_id = AsyncMock(
            return_value=False
        )

        async with captured_wide_event() as wide:
            result = await _apply(SubscriptionEventKind.ON_HOLD)

        assert result == SubscriptionEventResult(SubscriptionEventOutcome.STALE, row_owner)
        assert wide["warnings"] == [
            {
                "msg": f"{LogTag.PAYMENT} Stale subscription event ignored at write time",
                "event_kind": "on_hold",
                "subscription_id": "sub_xyz789",
                "event_at": "2025-03-02T00:00:00Z",
            }
        ]
        mock_subscription_plan_cache_drop.assert_not_awaited()
        mock_track_subscription.assert_not_called()


@pytest.fixture
def posthog_client() -> Iterator[MagicMock]:
    client = MagicMock()
    with patch("app.services.analytics_service._get_posthog_client", return_value=client):
        yield client


def _person_properties(client: MagicMock) -> dict[str, Any]:
    [call] = client.set.call_args_list
    return call.kwargs["properties"]


@pytest.mark.unit
@pytest.mark.usefixtures("mock_subscription_plan_cache_drop")
class TestEveryStatusTransitionSetsThePaidPersonProperties:
    """Paid status in PostHog is the row's status, set on every transition, never inferred from events."""

    @pytest.mark.regression
    @pytest.mark.parametrize("kind", [SubscriptionEventKind.ON_HOLD, SubscriptionEventKind.FAILED])
    async def test_a_lapse_unsubscribes_the_person_and_is_captured(
        self,
        kind: SubscriptionEventKind,
        mock_webhook_subscription_repository,
        posthog_client,
        owed: OwedEffects,
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            side_effect=[_row(last_event_at=None), _row(status=kind.value, last_event_at=NOW)]
        )

        await _apply(kind)

        await owed.run(PaidPersonSync)

        assert _person_properties(posthog_client) == {
            "plan": "free",
            "is_subscribed": False,
            "subscription_status": kind.value,
            "subscription_cancel_at_period_end": False,
        }
        sent = posthog_client.capture.call_args.kwargs
        assert (sent["event"], sent["properties"]["status"]) == ("subscription:lapsed", kind.value)

    @pytest.mark.regression
    async def test_a_scheduled_cancel_keeps_the_person_subscribed_until_expiry(
        self, mock_webhook_subscription_repository, posthog_client, owed: OwedEffects
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            side_effect=[
                _row(last_event_at=None),
                _row(cancel_at_next_billing_date=True, last_event_at=NOW),
            ]
        )

        await _apply(SubscriptionEventKind.CANCELLED, cancel_at_next_billing_date=True)

        await owed.run(PaidPersonSync)

        assert _person_properties(posthog_client) == {
            "plan": "pro",
            "is_subscribed": True,
            "subscription_status": "active",
            "subscription_cancel_at_period_end": True,
        }

    @pytest.mark.regression
    async def test_a_lapse_overtaken_by_a_newer_renewal_leaves_the_person_subscribed(
        self, mock_webhook_subscription_repository, posthog_client, owed: OwedEffects
    ) -> None:
        """A delivery that resumes after a newer one already wrote must send the row's state now, not its own snapshot."""
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            side_effect=[_row(last_event_at=None), _row(status="active", last_event_at=NOW)]
        )

        await _apply(SubscriptionEventKind.FAILED)

        await owed.run(PaidPersonSync)

        assert _person_properties(posthog_client)["is_subscribed"] is True

    @pytest.mark.regression
    async def test_a_lapse_of_an_old_subscription_keeps_a_user_with_a_replacement_subscribed(
        self,
        mock_webhook_subscription_repository: MagicMock,
        posthog_client: MagicMock,
        owed: OwedEffects,
    ) -> None:
        """The person is the user, not the subscription the delivery named."""
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            side_effect=[
                _row(status="on_hold", last_event_at=None),
                _row(status="failed", last_event_at=NOW),
            ]
        )
        mock_webhook_subscription_repository.get_active_for_user = AsyncMock(
            return_value=_row(dodo_subscription_id="sub_replacement", last_event_at=NOW)
        )

        await _apply(SubscriptionEventKind.FAILED)

        await owed.run(PaidPersonSync)

        mock_webhook_subscription_repository.get_active_for_user.assert_awaited_once_with(
            FAKE_USER_ID
        )
        assert _person_properties(posthog_client) == {
            "plan": "pro",
            "is_subscribed": True,
            "subscription_status": "active",
            "subscription_cancel_at_period_end": False,
        }

    async def test_a_recovery_from_hold_resubscribes_the_person(
        self, mock_webhook_subscription_repository, posthog_client, owed: OwedEffects
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            side_effect=[_row(status="on_hold", last_event_at=None), _row(last_event_at=NOW)]
        )

        await _apply(SubscriptionEventKind.RENEWED)

        await owed.run(PaidPersonSync)

        assert _person_properties(posthog_client)["is_subscribed"] is True

    async def test_a_zero_amount_discount_code_subscriber_is_subscribed(
        self,
        mock_webhook_subscription_repository,
        mock_webhook_user_repository,
        owed,
        posthog_client,
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(return_value=None)

        await _apply(SubscriptionEventKind.ACTIVATED, recurring_pre_tax_amount=0)

        await owed.run(PaidPersonSync)

        assert _person_properties(posthog_client) == {
            "plan": "pro",
            "is_subscribed": True,
            "subscription_status": "active",
            "subscription_cancel_at_period_end": False,
        }

    async def test_a_row_gone_after_its_own_write_still_lapses_the_workflows(
        self, mock_webhook_subscription_repository, posthog_client, owed: OwedEffects
    ) -> None:
        """A redelivery reads the written row as unchanged, so a raise here strands the workflows."""
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            side_effect=[_row(last_event_at=None), None]
        )

        with patch(f"{EVENTS_MODULE}.log") as log:
            result = await _apply(SubscriptionEventKind.FAILED)
            await owed.run(PaidPersonSync)

        assert result.outcome is SubscriptionEventOutcome.APPLIED
        assert owed.payloads.count(OWED_PAUSE) == 1
        posthog_client.set.assert_not_called()
        log.error.assert_called_once_with(
            f"{LogTag.PAYMENT} Paid person properties not synced: the row is gone",
            subscription_id="sub_xyz789",
            user_id=FAKE_USER_ID,
        )

    async def test_an_unreadable_row_fails_the_sync_for_the_drain_to_retry(
        self,
        mock_webhook_subscription_repository: MagicMock,
        posthog_client: MagicMock,
        owed: OwedEffects,
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            side_effect=[_row(last_event_at=None), RepositoryError("down")]
        )

        result = await _apply(SubscriptionEventKind.FAILED)

        assert result.outcome is SubscriptionEventOutcome.APPLIED
        assert owed.payloads.count(OWED_PAID_PERSON) == 1
        with pytest.raises(RepositoryError):
            await owed.run(PaidPersonSync)
        posthog_client.set.assert_not_called()

    async def test_a_plan_change_leaves_the_paid_status_alone(
        self, mock_webhook_subscription_repository, posthog_client, owed: OwedEffects
    ) -> None:
        mock_webhook_subscription_repository.get_by_seller_id = AsyncMock(
            return_value=_row(product_id="prod_old", last_event_at=None)
        )

        await _apply(SubscriptionEventKind.PLAN_CHANGED)
        await owed.run(PaidPersonSync)

        posthog_client.set.assert_not_called()
