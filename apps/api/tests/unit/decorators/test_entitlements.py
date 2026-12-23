"""The paywall gate: require_active_subscription and its helpers.

Distinct from tiered rate limiting — this blocks access outright for a plan
with none at all, rather than capping usage. The 402 wire shape is fixed (the
frontend is built against it), so the contract tests assert the exact body.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import time_machine

from app.decorators.entitlements import (
    PAYWALL_MESSAGE,
    SubscriptionRequiredException,
    is_paid,
    require_active_subscription,
)
from app.models.payment_models import PlanType
from shared.py.analytics import UserId
from shared.py.analytics.catalog import billing
from shared.py.analytics.catalog.billing import PaywallBlocked
from tests import helpers
from tests.helpers import at

pytestmark = pytest.mark.unit

ENT = "app.decorators.entitlements"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
# require_subscription resolves the caller via app.core.request_context.resolve_caller,
# which reads get_authenticated_user from its own module — not re-imported into
# entitlements.py — so tests patch it at the source.
RCX = "app.core.request_context"


def _checkout(payment_link: str) -> MagicMock:
    checkout = MagicMock()
    checkout.checkout.payment_link = payment_link
    return checkout


class TestIsPaid:
    """The one entitlement answer every decision surface reads.

    The cached tier lags a payment by up to its TTL. A cached PRO is trusted;
    a cached FREE is confirmed against the database once, and a live
    subscription found there drops the stale key so the next read is right.
    """

    async def test_a_cached_pro_is_trusted_without_a_database_read(self) -> None:
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type", AsyncMock(return_value=PlanType.PRO)
            ) as cached,
            patch(f"{ENT}.payment_service.get_user_subscription_status") as fresh,
        ):
            assert await is_paid(USER_ID) is True
        cached.assert_awaited_once_with(USER_ID)
        fresh.assert_not_called()

    async def test_a_cached_free_is_confirmed_from_the_row_and_the_stale_key_dropped(
        self,
    ) -> None:
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type", AsyncMock(return_value=PlanType.FREE)
            ),
            patch(
                f"{ENT}.payment_service.get_user_subscription_status",
                AsyncMock(return_value=MagicMock(plan_type=PlanType.PRO)),
            ) as fresh,
            patch(f"{ENT}.invalidate_plan_cache", new_callable=AsyncMock) as invalidate,
        ):
            assert await is_paid(USER_ID) is True
        fresh.assert_awaited_once_with(USER_ID)
        invalidate.assert_awaited_once_with(USER_ID)

    async def test_a_free_user_is_refused_and_the_cache_left_alone(self) -> None:
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type", AsyncMock(return_value=PlanType.FREE)
            ),
            patch(
                f"{ENT}.payment_service.get_user_subscription_status",
                AsyncMock(return_value=MagicMock(plan_type=PlanType.FREE)),
            ),
            patch(f"{ENT}.invalidate_plan_cache", new_callable=AsyncMock) as invalidate,
        ):
            assert await is_paid(USER_ID) is False
        invalidate.assert_not_awaited()

    async def test_every_user_is_paid_where_plans_are_not_enforced(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Regression: self-host answered False, blocking bot chat, reminders and workflows."""
        from app.config.settings import settings

        monkeypatch.setattr(settings, "ENV", "selfhost")
        unreachable = AsyncMock(side_effect=AssertionError("no plan store without plans"))
        with (
            patch("app.services.payments.payment_service.redis_cache.get", unreachable),
            patch(
                "app.services.payments.payment_service.subscription_repository.get_active_for_user",
                unreachable,
            ),
        ):
            assert await is_paid(USER_ID) is True


class TestRequireActiveSubscription:
    async def test_pro_user_passes_without_minting_a_checkout_link(self) -> None:
        checkout_mock = AsyncMock()
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.PRO),
            ) as plan,
            patch(f"{ENT}.payment_service.create_pro_checkout", new=checkout_mock),
        ):
            await require_active_subscription(USER_ID, feature="chat")  # must not raise
        checkout_mock.assert_not_called()
        # The plan read is for THIS user; a lost id would read some default tier.
        plan.assert_awaited_once_with(USER_ID)

    async def test_a_cached_free_is_confirmed_from_the_row_before_blocking(self) -> None:
        """The gate runs the same is_paid rule as every other surface."""
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.FREE),
            ),
            patch(
                f"{ENT}.payment_service.get_user_subscription_status",
                AsyncMock(return_value=MagicMock(plan_type=PlanType.PRO)),
            ),
            patch(f"{ENT}.invalidate_plan_cache", new_callable=AsyncMock) as invalidate,
            patch(f"{ENT}.capture") as mock_capture,
        ):
            await require_active_subscription(USER_ID, feature="chat")  # must not raise

        invalidate.assert_awaited_once_with(USER_ID)
        mock_capture.assert_not_called()

    async def test_free_user_gets_the_exact_402_wire_contract(self) -> None:
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.FREE),
            ),
            patch(f"{ENT}.settings.PAYWALL_DISCOUNT_CODE", None),
            patch(f"{ENT}.log") as mock_log,
        ):
            with pytest.raises(SubscriptionRequiredException) as exc_info:
                await require_active_subscription(USER_ID, feature="chat_stream_endpoint")

        exc = exc_info.value
        assert exc.status_code == 402
        assert exc.detail == {
            "code": "subscription_required",
            "message": PAYWALL_MESSAGE,
            "checkout_url": None,
            "discount_code": None,
        }
        mock_log.warning.assert_called_once_with(
            "Subscription required, blocking request",
            user={"id": USER_ID},
            payment={"operation": "paywall_gate", "feature": "chat_stream_endpoint"},
        )

    async def test_blocking_never_touches_dodo(self) -> None:
        """The deny path costs one cached plan read and nothing else, since it runs on every authenticated request."""
        checkout_mock = AsyncMock(return_value=_checkout("https://checkout.dodo.test/abc"))
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.FREE),
            ),
            patch(f"{ENT}.payment_service.create_pro_checkout", new=checkout_mock),
        ):
            with pytest.raises(SubscriptionRequiredException):
                await require_active_subscription(USER_ID, feature="chat")

        checkout_mock.assert_not_awaited()

    async def test_discount_code_travels_when_configured(self) -> None:
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.FREE),
            ),
            patch(f"{ENT}.settings.PAYWALL_DISCOUNT_CODE", "SAVE20"),
        ):
            with pytest.raises(SubscriptionRequiredException) as exc_info:
                await require_active_subscription(USER_ID, feature="chat")

        assert at(exc_info.value.detail, "discount_code") == "SAVE20"
        assert at(exc_info.value.detail, "checkout_url") is None

    async def test_block_is_captured_against_the_blocked_users_own_profile(
        self, fake_redis
    ) -> None:
        """The paywall event must carry the blocked user's id, not an anonymous one — bot and worker paths have no request context."""
        client = MagicMock()
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.FREE),
            ),
            patch("app.services.analytics_service._get_posthog_client", return_value=client),
        ):
            with pytest.raises(SubscriptionRequiredException):
                await require_active_subscription(USER_ID, feature="get_token")
            await helpers.drain_at_most_once_sends()

        sent = client.capture.call_args.kwargs
        assert (sent["distinct_id"], sent["event"]) == (
            UserId(USER_ID).distinct_id,
            PaywallBlocked.event,
        )
        assert sent["properties"]["feature"] == "get_token"

    async def test_pro_user_is_never_captured_as_blocked(self, fake_redis) -> None:
        client = MagicMock()
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.PRO),
            ),
            patch("app.services.analytics_service._get_posthog_client", return_value=client),
        ):
            await require_active_subscription(USER_ID, feature="get_token")

        client.capture.assert_not_called()


class TestOneBlockIsCountedPerRouteWindow:
    """A page load hits ~5 gated routes and a reload repeats them; each must not be a new block."""

    @pytest.mark.regression
    async def test_repeated_blocks_on_one_route_are_captured_once(self, fake_redis) -> None:
        client = MagicMock()
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.FREE),
            ),
            patch("app.services.analytics_service._get_posthog_client", return_value=client),
        ):
            for _ in range(5):
                with pytest.raises(SubscriptionRequiredException):
                    await require_active_subscription(USER_ID, feature="/api/v1/conversations")
            await helpers.drain_at_most_once_sends()

        assert [c.kwargs["event"] for c in client.capture.call_args_list] == ["paywall:blocked"]

    async def test_another_route_is_its_own_block(self, fake_redis) -> None:
        client = MagicMock()
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.FREE),
            ),
            patch("app.services.analytics_service._get_posthog_client", return_value=client),
        ):
            for feature in ("/api/v1/conversations", "/api/v1/notifications"):
                with pytest.raises(SubscriptionRequiredException):
                    await require_active_subscription(USER_ID, feature=feature)
            await helpers.drain_at_most_once_sends()

        assert [c.kwargs["properties"]["feature"] for c in client.capture.call_args_list] == [
            "/api/v1/conversations",
            "/api/v1/notifications",
        ]

    async def test_a_blocks_dedupe_key_expires_with_its_window(self, fake_redis) -> None:
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.FREE),
            ),
            patch("app.services.analytics_service._get_posthog_client", return_value=MagicMock()),
        ):
            with pytest.raises(SubscriptionRequiredException):
                await require_active_subscription(USER_ID, feature="/api/v1/conversations")
            await helpers.drain_at_most_once_sends()

        [key] = await fake_redis.keys("*")
        assert await fake_redis.ttl(key) == billing.PAYWALL_BLOCKED_WINDOW.total_seconds()

    @time_machine.travel(datetime(2026, 10, 8, 10, 37, 12, tzinfo=UTC), tick=False)
    async def test_a_block_is_stamped_at_the_start_of_its_window(self, fake_redis) -> None:
        """Every repeat inside the hour must share one timestamp, or PostHog keeps each as a row."""
        client = MagicMock()
        with (
            patch(
                f"{ENT}.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.FREE),
            ),
            patch("app.services.analytics_service._get_posthog_client", return_value=client),
        ):
            with pytest.raises(SubscriptionRequiredException):
                await require_active_subscription(USER_ID, feature="/api/v1/conversations")
            await helpers.drain_at_most_once_sends()

        assert client.capture.call_args.kwargs["timestamp"] == datetime(2026, 10, 8, 10, tzinfo=UTC)
