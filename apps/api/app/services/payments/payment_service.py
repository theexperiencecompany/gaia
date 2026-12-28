"""Streamlined Dodo Payments integration service."""

import asyncio
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal, TypedDict, cast

from dodopayments import DodoPayments, NotFoundError
from dodopayments.types import Payment, Subscription
from fastapi import HTTPException
from pydantic import BaseModel

from app.config.settings import settings
from app.constants.cache import (
    ACTIVE_PLANS_CACHE_KEY,
    ALL_PLANS_CACHE_KEY,
    CHECKOUT_SCAN_MISS_CACHE_PREFIX,
    CHECKOUT_SCAN_MISS_TTL,
    SUBSCRIPTION_BILLING_DAY_CACHE_PREFIX,
    SUBSCRIPTION_PLAN_CACHE_PREFIX,
    SUBSCRIPTION_PLAN_CACHE_TTL,
)
from app.constants.log_tags import LogTag
from app.constants.payments import (
    CHECKOUT_SESSION_SCAN_LIMIT,
    DODO_CHECKOUT_THEME,
    DODO_TEST_MODE_BILLING_ADDRESS,
    DODO_TEST_MODE_PHONE_NUMBER,
    PAYMENT_HISTORY_LIMIT,
    SOLD_BY_APPLE_MESSAGE,
)
from app.db.redis import redis_cache
from app.db.repositories.checkout_sessions import checkout_session_repository
from app.db.repositories.plans import plan_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.models.payment_models import (
    PAYMENT_RESULT_PATH,
    CheckoutSessionDocument,
    CheckoutSource,
    CreateSubscriptionResponse,
    CustomerPortalLink,
    PaymentDetail,
    PaymentHistoryEntry,
    PaymentRefund,
    PaymentVerificationResponse,
    PlanDuration,
    PlanResponse,
    PlanTier,
    PlanType,
    ProCheckout,
    Seller,
    SubscriptionDetails,
    SubscriptionDocument,
    SubscriptionPrice,
    SubscriptionStatus,
    SubscriptionUpdate,
    UserSubscriptionStatus,
)
from app.models.webhook_models import DodoSubscriptionData
from app.services.payments.apple.products import (
    APPLE_PLAN_OF_PRODUCT,
    APPLE_PRODUCT_IDS,
    is_sold_through_apple,
)
from app.services.payments.dodo_snapshot import dodo_snapshot
from app.services.payments.plan_cache import invalidate_plan_cache
from app.services.payments.subscription_events import (
    SubscriptionEvent,
    SubscriptionEventKind,
    SubscriptionEventOutcome,
    apply_subscription_event,
    resolve_subscription_owner,
)
from shared.py.wide_events import log

INVOICE_NOT_FOUND = "Invoice not found"


class CheckoutScanOutcome(StrEnum):
    """Why a verify found no subscription behind the user's checkout sessions.

    Only MISS — every session answered, none paid — is cached; the other
    two are exactly what the client's next retry should ask about again.
    """

    MISS = "miss"
    CACHED_MISS = "cached_miss"
    INCONCLUSIVE = "inconclusive"


class _CachedPlanType(TypedDict, total=False):
    """The record get_cached_plan_type caches under SUBSCRIPTION_PLAN_CACHE_PREFIX."""

    plan_type: str


class _CachedBillingDay(BaseModel):
    """The record get_cached_billing_day caches under SUBSCRIPTION_BILLING_DAY_CACHE_PREFIX."""

    billing_day: int | None


#: Statuses whose subscription can still be cancelled at period end.
_CANCELLABLE_STATUSES = frozenset(
    {
        SubscriptionStatus.ACTIVE.value,
        SubscriptionStatus.ON_HOLD.value,
        SubscriptionStatus.FAILED.value,
        SubscriptionStatus.PENDING.value,
    }
)


def _subscription_status(value: str | None) -> SubscriptionStatus:
    """Map a stored Dodo status string; an unknown value degrades to PENDING, logged."""
    try:
        return SubscriptionStatus(value) if value else SubscriptionStatus.PENDING
    except ValueError:
        log.warning(
            f"{LogTag.PAYMENT} Unknown subscription status read as pending",
            failure_reason="unknown_subscription_status",
            subscription_status=value,
        )
        return SubscriptionStatus.PENDING


#: A subscription's billing interval in the sellers' word for it; a day or a week is no cycle GAIA sells.
_CYCLE_OF_INTERVAL: dict[str | None, PlanDuration] = {
    "Month": PlanDuration.MONTHLY,
    "Year": PlanDuration.YEARLY,
}


def _price_paid(subscription: SubscriptionDocument) -> SubscriptionPrice | None:
    """Return what this person pays each period; None for a grant nobody pays for."""
    amount = subscription.price_amount or subscription.recurring_pre_tax_amount
    cycle = _CYCLE_OF_INTERVAL.get(subscription.payment_frequency_interval)
    if amount is None or subscription.currency is None or cycle is None:
        return None
    return SubscriptionPrice(amount=amount, currency=subscription.currency, billing_cycle=cycle)


def _billing_day(subscription: SubscriptionDocument | None) -> int | None:
    """Return the day of month a subscription bills on (UTC), from Dodo's billing dates."""
    if subscription is None:
        return None
    for billed in (subscription.next_billing_date, subscription.previous_billing_date):
        if billed:
            return billed.astimezone(UTC).day
    return subscription.created_at.day


def _catalogue(plans: list[PlanResponse]) -> list[PlanResponse]:
    """Return the plans on sale, each Pro one with its App Store product where the app sells it."""
    in_app = is_sold_through_apple()
    return [
        plan.model_copy(update={"apple_product_id": APPLE_PRODUCT_IDS[plan.duration]})
        if in_app and plan.plan_type is PlanTier.PRO
        else plan
        for plan in plans
        if plan.plan_type is not PlanTier.FREE
    ]


class DodoPaymentService:
    """Streamlined Dodo Payments service."""

    def __init__(self) -> None:
        try:
            environment: Literal["live_mode", "test_mode"] = (
                "live_mode" if settings.deployment.bills else "test_mode"
            )

            # DODO_PAYMENTS_BASE_URL points the SDK at a non-default endpoint
            # (stub or sandbox mirror). When set it wins over the
            # environment-derived URL, and the SDK requires environment be omitted.
            if settings.DODO_PAYMENTS_BASE_URL:
                self.client = DodoPayments(
                    bearer_token=settings.DODO_PAYMENTS_API_KEY,
                    base_url=settings.DODO_PAYMENTS_BASE_URL,
                )
            else:
                self.client = DodoPayments(
                    bearer_token=settings.DODO_PAYMENTS_API_KEY,
                    environment=environment,
                )
        except Exception as e:
            # Self-host has no Dodo by design, so log info; every other
            # environment (including dev, which mirrors production) logs the
            # failure as an error.
            if not settings.deployment.enforces_plans:
                log.info(
                    f"{LogTag.PAYMENT} Dodo payments not configured — "
                    "billing disabled on self-host",
                    error=str(e),
                )
            else:
                log.error(
                    f"{LogTag.PAYMENT} Failed to instantiate dodo payments",
                    error=str(e),
                    error_type=type(e).__name__,
                )

    async def get_plans(self, active_only: bool = True) -> list[PlanResponse]:
        """Get subscription plans with caching."""
        cache_key = ACTIVE_PLANS_CACHE_KEY if active_only else ALL_PLANS_CACHE_KEY

        # Try cache first: the PlanResponse dumps written below.
        cached = cast("list[dict[str, object]] | None", await redis_cache.get(cache_key))
        if cached:
            try:
                # Try to create PlanResponse objects from cached data
                plan_responses = []
                for plan_data in cached:
                    # Ensure dodo_product_id exists in cached data
                    if "dodo_product_id" not in plan_data:
                        plan_data["dodo_product_id"] = ""
                    plan_responses.append(PlanResponse.model_validate(plan_data))
                return _catalogue(plan_responses)
            except Exception:
                # If cached data is incompatible, clear cache and fetch fresh
                await redis_cache.delete(cache_key)

        # Fetch from database
        plans = await plan_repository.list_plans(active_only=active_only)

        plan_responses = [
            PlanResponse(
                id=plan.id,
                dodo_product_id=plan.dodo_product_id or "",
                name=plan.name,
                plan_type=plan.plan_type,
                description=plan.description,
                amount=plan.amount,
                currency=plan.currency,
                duration=plan.duration,
                max_users=plan.max_users,
                features=plan.features,
                is_active=plan.is_active,
                created_at=plan.created_at,
                updated_at=plan.updated_at,
            )
            for plan in plans
        ]

        # Cache result — full catalogue, including the free row, so the cache
        # stays a faithful mirror of the DB; the free row is filtered on every
        # read path instead (see the cache-hit branch above).
        await redis_cache.set(cache_key, [plan.model_dump() for plan in plan_responses])
        return _catalogue(plan_responses)

    async def create_subscription(
        self,
        user_id: str,
        product_id: str,
        quantity: int = 1,
        discount_code: str | None = None,
        return_path: str = PAYMENT_RESULT_PATH,
    ) -> CreateSubscriptionResponse:
        """Create subscription via Checkout Sessions; show promo code field and get hosted checkout url.

        return_path is where Dodo sends the browser afterwards, relative to
        the frontend origin; the caller derives it from the checkout's source.
        """
        log.set(payment={"event_type": "create_subscription", "status": "initiated"})

        user = await user_repository.get(user_id)
        if not user:
            raise HTTPException(404, "User not found")

        # Check for existing active subscription
        existing = await subscription_repository.get_active_for_user(user_id)
        if existing and not existing.is_test_purchase:
            raise HTTPException(409, "Active subscription exists")

        # Create hosted checkout session (preferred over deprecated subscriptions.create)
        try:
            customer: dict[str, str] = {
                "email": user.email,
                "name": user.name or "User",
            }
            params: dict[str, Any] = {
                "product_cart": [
                    {
                        "product_id": product_id,
                        "quantity": quantity,
                    }
                ],
                "customer": customer,
                "feature_flags": {
                    # This renders the promo/discount code input on the hosted page
                    "allow_discount_code": True,
                    # Allow customers to change their billing address country
                    "allow_customer_editing_country": True,
                    # Wallets, email, billing and card on one page, no Continue to Payment step
                    "single_page": True,
                },
                "return_url": f"{settings.FRONTEND_URL}{return_path}",
                # The app is dark-only; Dodo's default follows the OS, which
                # flashed a white sheet over GAIA for every light-mode user.
                "customization": {"theme": DODO_CHECKOUT_THEME},
                "metadata": {"user_id": user_id, "product_id": product_id},
                "subscription_data": {
                    # Use product's stored price; override trial if needed
                },
            }
            if discount_code:
                # Pre-apply a known discount (customer can still edit it on the page)
                params["discount_code"] = discount_code
            if settings.deployment.dev_tools:
                # Local dev only: prefills everything but the card, and a card
                # used once is offered back as a saved method, so a developer
                # pays in one click after the first run.
                params["billing_address"] = dict(DODO_TEST_MODE_BILLING_ADDRESS)
                customer["phone_number"] = DODO_TEST_MODE_PHONE_NUMBER
                params["show_saved_payment_methods"] = True

            # The Dodo SDK's client is synchronous — run it off the event loop so a
            # slow HTTP round-trip doesn't stall other requests.
            checkout_session = await asyncio.to_thread(
                self.client.checkout_sessions.create, **params
            )
        except Exception as e:
            log.error(
                f"{LogTag.PAYMENT} Error creating Dodo checkout session",
                error=str(e),
                error_type=type(e).__name__,
                user_id=user_id,
            )
            raise HTTPException(502, f"Payment service error: {e!s}") from e

        # Look up plan name for richer logging
        plan_name: str | None = None
        try:
            plans = await self.get_plans(active_only=False)
            matched_plan = next((p for p in plans if p.dodo_product_id == product_id), None)
            if matched_plan:
                plan_name = matched_plan.name
        except Exception as e:  # nosec B110
            log.warning(f"{LogTag.PAYMENT} Failed to resolve plan name for logging", error=str(e))

        log.set(
            payment={
                "subscription_id": checkout_session.session_id,
                "plan_name": plan_name,
                "status": "created",
                "provider": "dodo",
            }
        )

        # Lets the result page resolve the purchase against Dodo even when the
        # subscription.active webhook hasn't landed yet (the webhook-vs-redirect
        # race); losing this record only disables that fallback.
        try:
            await checkout_session_repository.create(
                CheckoutSessionDocument(
                    session_id=checkout_session.session_id,
                    user_id=user_id,
                    product_id=product_id,
                    created_at=datetime.now(UTC),
                )
            )
        except Exception as e:
            log.error(
                f"{LogTag.PAYMENT} Failed to record checkout session",
                error=str(e),
                error_type=type(e).__name__,
                user_id=user_id,
                session_id=checkout_session.session_id,
            )
        # "None of this user's sessions is paid" was judged against the
        # sessions that existed; this one is not among them.
        await redis_cache.delete(f"{CHECKOUT_SCAN_MISS_CACHE_PREFIX}{user_id}")

        return CreateSubscriptionResponse(
            subscription_id=checkout_session.session_id,
            payment_link=checkout_session.checkout_url,
            status="payment_link_created",
        )

    async def cancel_subscription(self, user_id: str) -> UserSubscriptionStatus:
        """Cancel the user's subscription in Dodo and mirror it locally.

        Cancels at the end of the current billing period (cancel_at_next_billing_date)
        so the user keeps Pro access until the period ends — matching the Terms'
        auto-renewal promise.
        """
        # The ACTIVE subscription is the one renewing; the latest row may be a
        # newer on-hold attempt beside an older active one. Fall back to the
        # latest only when nothing is active (recovery states stay cancellable).
        subscription = await subscription_repository.get_active_for_user(
            user_id, seller=Seller.DODO
        ) or (await subscription_repository.get_latest_for_user(user_id))
        if not subscription or subscription.status not in _CANCELLABLE_STATUSES:
            raise HTTPException(404, "No subscription to cancel")

        if subscription.dodo_subscription_id is None:
            raise HTTPException(409, SOLD_BY_APPLE_MESSAGE)

        await self.stop_renewal(subscription)
        return await self.get_user_subscription_status(user_id)

    async def stop_renewal(self, subscription: SubscriptionDocument) -> None:
        """Cancel one Dodo subscription at its period's end and record it: Pro lasts until then.

        Raises HTTPException 502 when Dodo refuses, or when no row matched its answer.
        """
        try:
            # The Dodo SDK's client is synchronous — run it off the event loop
            # so a slow HTTP round-trip doesn't stall other requests.
            updated = await asyncio.to_thread(
                self.client.subscriptions.update,
                subscription.seller_id,
                cancel_at_next_billing_date=True,
            )
        except Exception as e:
            log.error(
                f"{LogTag.PAYMENT} Error cancelling subscription in Dodo",
                error_type=type(e).__name__,
                error=str(e),
            )
            raise HTTPException(502, f"Payment service error: {e!s}") from e

        # Recorded as the scheduled cancel that was asked for, whatever status
        # Dodo reports back: the same reducer keeps the user on Pro until
        # subscription.expired, and the webhook that follows finds it written.
        applied = await apply_subscription_event(
            SubscriptionEvent(
                kind=SubscriptionEventKind.CANCELLED,
                occurred_at=datetime.now(UTC),
                data=dodo_snapshot(
                    DodoSubscriptionData.model_validate(
                        {**updated.model_dump(), "cancel_at_next_billing_date": True}
                    )
                ),
            )
        )
        if applied.outcome is SubscriptionEventOutcome.NO_ROW:
            # Dodo accepted the cancellation but no local row matched — surfacing
            # success here would leave the user's status stale and silently drop
            # the change. Fail loud so it gets attention instead of looking done.
            log.error(
                f"{LogTag.PAYMENT} Cancellation not mirrored locally; no subscription row matched",
                dodo_subscription_id=subscription.seller_id,
                user_id=subscription.user_id,
            )
            raise HTTPException(
                502,
                "Cancellation processed by Dodo but could not be recorded locally",
            )

    async def _reconcile_subscription_with_dodo(
        self, user_id: str, subscription_id: str
    ) -> SubscriptionDocument | None:
        """Recover a paid user whose subscription.active webhook never landed.

        subscription_id comes off the Dodo return URL, so it is a hint the
        client could forge: Dodo is asked what it actually is, and it is only
        acted on once active and demonstrably this user's, through the same
        path the webhook uses.
        """
        try:
            remote = await asyncio.to_thread(self.client.subscriptions.retrieve, subscription_id)
        except NotFoundError:
            log.warning(
                f"{LogTag.PAYMENT} Dodo has no such subscription to reconcile",
                failure_reason="subscription_not_found",
                user_id=user_id,
            )
            return None

        return await self._activate_verified_subscription(user_id, remote)

    async def _activate_verified_subscription(
        self, user_id: str, remote: Subscription
    ) -> SubscriptionDocument | None:
        """Record a Dodo subscription for user_id through the shared write path.

        Both recovery routes end here, so neither can drift from the webhook:
        acted on only once Dodo reports it active and demonstrably this user's,
        then written by the same reducer the webhook goes through — which also
        drops the cached plan tier and restores lapsed workflows.
        """
        sub_data = DodoSubscriptionData.model_validate(remote.model_dump(mode="json"))
        if sub_data.status != SubscriptionStatus.ACTIVE.value:
            log.warning(
                f"{LogTag.PAYMENT} Dodo subscription is not active; nothing to reconcile",
                failure_reason="subscription_not_active",
                subscription_status=sub_data.status,
                user_id=user_id,
            )
            return None

        snapshot = dodo_snapshot(sub_data)
        owner_id = await resolve_subscription_owner(snapshot)
        if owner_id != user_id:
            log.audit(
                "payment verification refused",
                actor=user_id,
                provider="dodo",
                reason="subscription_owner_mismatch",
            )
            return None

        await apply_subscription_event(
            SubscriptionEvent(
                kind=SubscriptionEventKind.ACTIVATED,
                occurred_at=datetime.now(UTC),
                data=snapshot,
            )
        )
        return await subscription_repository.get_active_for_user(user_id)

    async def _subscription_behind_checkout(
        self, checkout: CheckoutSessionDocument
    ) -> Subscription | None:
        """Return the Dodo subscription this checkout session was paid for, if it was.

        None is the ordinary answer for a session nobody paid, or for a
        settled one-off payment with no subscription behind it. A Dodo API
        failure propagates: the scan decides what one unanswerable session
        means for the rest.
        """
        checkout_status = await asyncio.to_thread(
            self.client.checkout_sessions.retrieve, checkout.session_id
        )
        payment_id = checkout_status.payment_id
        if not payment_id or checkout_status.payment_status != "succeeded":
            return None

        payment = await asyncio.to_thread(self.client.payments.retrieve, payment_id)
        subscription_id = cast("str | None", getattr(payment, "subscription_id", None))
        if not subscription_id:
            # Payment settled but has no subscription behind it.
            return None

        return await asyncio.to_thread(self.client.subscriptions.retrieve, subscription_id)

    async def _materialize_subscription_from_dodo(
        self, user_id: str
    ) -> SubscriptionDocument | None:
        """Resolve this user's recent checkout sessions against Dodo and record whichever was paid.

        Covers the webhook-vs-redirect race. Scans every session, not the newest — each paywall
        block mints a link, so the paid one is rarely latest; one failure doesn't end the scan.
        Only a conclusive miss is cached, for CHECKOUT_SCAN_MISS_TTL (client retries 8x in ~50s).
        Ownership and the write are settled by _activate_verified_subscription.
        """
        miss_key = f"{CHECKOUT_SCAN_MISS_CACHE_PREFIX}{user_id}"
        if await redis_cache.get(miss_key):
            log.set_ns("payment", checkout_scan=CheckoutScanOutcome.CACHED_MISS.value)
            return None

        sessions = await checkout_session_repository.list_recent_for_user(
            user_id, limit=CHECKOUT_SESSION_SCAN_LIMIT
        )
        found = await self._scan_checkout_sessions(user_id, sessions)
        if isinstance(found, SubscriptionDocument):
            return found
        log.set_ns("payment", checkout_scan=found.value)
        if found is CheckoutScanOutcome.MISS:
            await redis_cache.set(miss_key, True, ttl=CHECKOUT_SCAN_MISS_TTL)
        return None

    async def _scan_checkout_sessions(
        self, user_id: str, sessions: list[CheckoutSessionDocument]
    ) -> SubscriptionDocument | CheckoutScanOutcome:
        """Return the activated subscription behind the first paid session, or why not."""
        outcome = CheckoutScanOutcome.MISS
        for checkout in sessions:
            try:
                subscription = await self._subscription_behind_checkout(checkout)
            except Exception as e:
                log.warning(
                    f"{LogTag.PAYMENT} Failed to resolve checkout with Dodo during verify",
                    error=str(e),
                    error_type=type(e).__name__,
                    user_id=user_id,
                    session_id=checkout.session_id,
                )
                outcome = CheckoutScanOutcome.INCONCLUSIVE
                continue
            if subscription is None:
                continue
            activated = await self._activate_verified_subscription(user_id, subscription)
            if activated:
                return activated
            outcome = CheckoutScanOutcome.INCONCLUSIVE
        return outcome

    async def verify_payment_completion(
        self, user_id: str, subscription_id: str | None = None
    ) -> PaymentVerificationResponse:
        """Whether this user's payment has landed, reconciling with Dodo if it hasn't.

        The webhook is the normal way a subscription becomes active. When it is
        dropped or rejected the local row never appears, so a caller that knows
        which subscription was just paid for can hand it over and have Dodo
        settle the question instead of stranding the user on the free tier.
        """
        subscription = await subscription_repository.get_active_for_user(user_id)

        if not subscription and subscription_id:
            subscription = await self._reconcile_subscription_with_dodo(user_id, subscription_id)

        if not subscription:
            # The Dodo redirect can land before the webhook is processed — ask
            # Dodo directly whether the checkout became active and record it
            # locally (idempotent with the webhook handler).
            subscription = await self._materialize_subscription_from_dodo(user_id)

        if not subscription:
            return PaymentVerificationResponse(
                payment_completed=False,
                message="No active subscription found",
            )

        # The row can exist while the gate still caches the pre-payment tier: a
        # 402 re-populates the key for five minutes, which can land after
        # activation dropped it — locking out a user just told "completed".
        await invalidate_plan_cache(user_id)

        return PaymentVerificationResponse(
            payment_completed=True,
            subscription_id=subscription.seller_id,
            message="Payment completed",
        )

    async def _subscription_in_effect(
        self, user_id: str
    ) -> tuple[SubscriptionDocument | None, Seller | None]:
        """Return the active subscription that goes on, and the other seller when it goes on too."""
        subscription = await subscription_repository.get_active_for_user(user_id)
        if subscription is None:
            return None, None
        other = Seller.DODO if subscription.seller is Seller.APPLE else Seller.APPLE
        second = await subscription_repository.get_active_for_user(user_id, seller=other)
        if second is None or second.is_test_purchase or second.cancel_at_next_billing_date:
            return subscription, None
        if subscription.cancel_at_next_billing_date:
            return second, None
        return subscription, other

    async def get_user_subscription_status(self, user_id: str) -> UserSubscriptionStatus:
        """Return the user's plan and subscription; every user is Pro where plans are not enforced."""
        if not settings.deployment.enforces_plans:
            return UserSubscriptionStatus(
                user_id=user_id,
                can_upgrade=False,
                can_downgrade=False,
                has_subscription=False,
                plan_type=PlanType.PRO,
            )
        subscription, also_paying = await self._subscription_in_effect(user_id)

        if subscription:
            plan = await self._plan_for_subscription(subscription)

            return UserSubscriptionStatus(
                user_id=user_id,
                current_plan=plan,
                subscription=subscription,
                latest_subscription=subscription,
                is_subscribed=True,
                has_subscription=True,
                has_ever_subscribed=True,
                seller=subscription.seller,
                price=_price_paid(subscription),
                next_billing_cycle=APPLE_PLAN_OF_PRODUCT.get(subscription.next_product_id),
                also_paying=also_paying,
                plan_type=PlanType.PRO,
                status=_subscription_status(subscription.status),
            )

        # No active row: report the newest subscription's real status so an
        # on_hold/failed payer sees recovery, not a generic upsell. A user who
        # never paid has no latest row and keeps the PENDING read.
        latest = await subscription_repository.get_latest_for_user(user_id)
        if latest is None:
            return UserSubscriptionStatus(
                user_id=user_id,
                current_plan=None,
                subscription=None,
                latest_subscription=None,
                is_subscribed=False,
                days_remaining=None,
                can_upgrade=True,
                can_downgrade=False,
                has_subscription=False,
                has_ever_subscribed=False,
                plan_type=PlanType.FREE,
                status=SubscriptionStatus.PENDING,
            )

        return UserSubscriptionStatus(
            user_id=user_id,
            current_plan=None,
            subscription=None,
            latest_subscription=latest,
            is_subscribed=False,
            days_remaining=None,
            can_upgrade=True,
            can_downgrade=latest.seller is Seller.DODO and latest.status in _CANCELLABLE_STATUSES,
            has_subscription=False,
            has_ever_subscribed=True,
            seller=latest.seller,
            price=_price_paid(latest),
            plan_type=PlanType.FREE,
            status=_subscription_status(latest.status),
        )

    async def _plan_for_subscription(
        self, subscription: SubscriptionDocument
    ) -> PlanResponse | None:
        """Return the catalogue entry this subscription was bought from, if it still exists.

        The catalogue is decoration on top of the authoritative subscription row —
        the user is subscribed whether or not their plan can be resolved — so a
        catalogue read that fails degrades to "no plan details" instead of taking
        the whole status lookup down. It is logged, never swallowed.
        """
        try:
            plans = await self.get_plans(active_only=False)
        except Exception as e:
            # Bounded fields, not provider error text: the warning stays
            # queryable without persisting unbounded upstream payloads.
            log.warning(
                f"{LogTag.PAYMENT} Could not resolve the plan behind a subscription",
                subscription_id=subscription.seller_id,
                failure_reason="plan_resolution_failed",
                error_type=type(e).__name__,
            )
            return None
        if subscription.seller is Seller.APPLE:
            cycle = APPLE_PLAN_OF_PRODUCT.get(subscription.product_id)
            return next(
                (p for p in plans if p.plan_type is PlanTier.PRO and p.duration is cycle), None
            )
        return next((p for p in plans if p.dodo_product_id == subscription.product_id), None)

    async def get_pro_plan(self, billing_cycle: PlanDuration) -> PlanResponse:
        """Return the purchasable Pro plan for this billing cycle."""
        plans = await self.get_plans(active_only=True)
        plan = next(
            (
                candidate
                for candidate in plans
                if candidate.plan_type is PlanTier.PRO and candidate.duration == billing_cycle
            ),
            None,
        )
        if plan is None:
            log.error(
                f"{LogTag.PAYMENT} No purchasable plan in the catalogue",
                billing_cycle=billing_cycle,
                active_plans=len(plans),
            )
            raise HTTPException(500, f"No purchasable {billing_cycle} plan is configured")
        return plan

    async def create_pro_checkout(
        self,
        user_id: str,
        billing_cycle: PlanDuration = PlanDuration.MONTHLY,
        source: CheckoutSource | None = None,
    ) -> ProCheckout:
        """Mint a hosted checkout session that upgrades this user to Pro.

        Every call mints fresh: Dodo sessions are single-use, so caching the
        last one would hand back its "link expired" page after a failed card.
        settings.PAYWALL_DISCOUNT_CODE is applied here rather than by callers,
        so every caller's pitch and link agree.
        """
        return_path = source.return_path if source else PAYMENT_RESULT_PATH
        plan = await self.get_pro_plan(billing_cycle)
        checkout = await self.create_subscription(
            user_id,
            plan.dodo_product_id,
            discount_code=settings.PAYWALL_DISCOUNT_CODE,
            return_path=return_path,
        )
        return ProCheckout(plan=plan, checkout=checkout)

    async def get_payment_history(
        self, user_id: str, limit: int = PAYMENT_HISTORY_LIMIT
    ) -> list[PaymentHistoryEntry]:
        """Return this user's charges, newest first.

        Dodo is the ledger — nothing local records individual charges — so this
        reads payments.list for every subscription the user has ever had,
        including cancelled and expired ones.
        """
        subscriptions = await subscription_repository.list_for_user(user_id)
        dodo_ids = [sub.dodo_subscription_id for sub in subscriptions if sub.dodo_subscription_id]
        if not dodo_ids:
            return []

        pages = await asyncio.gather(
            *(
                asyncio.to_thread(
                    self.client.payments.list, subscription_id=dodo_id, page_size=limit
                )
                for dodo_id in dodo_ids
            )
        )
        entries = [
            PaymentHistoryEntry(
                payment_id=payment.payment_id,
                status=payment.status,
                amount=payment.total_amount,
                currency=payment.currency,
                created_at=payment.created_at,
                payment_method=payment.payment_method,
            )
            for page in pages
            for payment in page.items
        ]
        entries.sort(key=lambda entry: entry.created_at, reverse=True)
        return entries[:limit]

    async def _subscription_customer_id(
        self, subscription: SubscriptionDocument, dodo_subscription_id: str
    ) -> str:
        """Return the Dodo customer id for this subscription, backfilled from Dodo when absent.

        Legacy rows predate the stored field; the remote read is the only way to
        learn the customer, and persisting it makes every later call local.
        """
        if subscription.customer_id:
            return subscription.customer_id
        try:
            remote = await asyncio.to_thread(
                self.client.subscriptions.retrieve, dodo_subscription_id
            )
        except NotFoundError as e:
            raise HTTPException(404, "No subscription found") from e
        customer_id = getattr(getattr(remote, "customer", None), "customer_id", None)
        if not customer_id:
            raise HTTPException(502, "Dodo subscription has no customer to open billing for")
        await subscription_repository.update(
            subscription.id, SubscriptionUpdate(customer_id=str(customer_id))
        )
        return str(customer_id)

    async def get_customer_portal_url(self, user_id: str) -> CustomerPortalLink:
        """Mint a Dodo customer-portal session: invoices, payment method, cancel, reactivation."""
        subscription = await subscription_repository.get_active_for_user(
            user_id, seller=Seller.DODO
        ) or (await subscription_repository.get_latest_for_user(user_id))
        if not subscription:
            raise HTTPException(404, "No subscription found")
        if subscription.dodo_subscription_id is None:
            raise HTTPException(409, SOLD_BY_APPLE_MESSAGE)
        customer_id = await self._subscription_customer_id(
            subscription, subscription.dodo_subscription_id
        )
        try:
            session = await asyncio.to_thread(
                self.client.customers.customer_portal.create, customer_id
            )
        except Exception as e:
            log.error(
                f"{LogTag.PAYMENT} Error creating customer portal session",
                error_type=type(e).__name__,
                error=str(e),
                user_id=user_id,
            )
            raise HTTPException(502, f"Payment service error: {e!s}") from e
        return CustomerPortalLink(url=session.link)

    async def get_invoice_pdf_bytes(self, user_id: str, payment_id: str) -> bytes:
        """Return the PDF bytes for one of this user's payments; ownership is checked first.

        A payment that is not this user's is a 404, never a leak of another customer's invoice.
        """
        await self._own_payment(user_id, payment_id)

        def _download() -> bytes:
            return self.client.invoices.payments.retrieve(payment_id).read()

        try:
            return await asyncio.to_thread(_download)
        except NotFoundError as e:
            raise HTTPException(404, INVOICE_NOT_FOUND) from e
        except Exception as e:
            log.error(
                f"{LogTag.PAYMENT} Error downloading invoice PDF",
                error_type=type(e).__name__,
                error=str(e),
                user_id=user_id,
                payment_id=payment_id,
            )
            raise HTTPException(502, f"Payment service error: {e!s}") from e

    async def get_payment(self, user_id: str, payment_id: str) -> PaymentDetail:
        """Return one of this user's charges in full: how it ended, why it failed, and what was given back."""
        payment = await self._own_payment(user_id, payment_id)
        return PaymentDetail(
            payment_id=payment.payment_id,
            status=payment.status,
            amount=payment.total_amount,
            currency=payment.currency,
            created_at=payment.created_at,
            card_last_four=payment.card_last_four,
            error_code=payment.error_code,
            error_message=payment.error_message,
            refunds=[
                PaymentRefund(
                    status=refund.status, amount=refund.amount, created_at=refund.created_at
                )
                for refund in payment.refunds
            ],
        )

    async def _own_payment(self, user_id: str, payment_id: str) -> Payment:
        """Return Dodo's record of a payment whose subscription is this user's; a 404 for any other.

        Dodo is the ledger, so ownership is settled against its own record of the payment.
        """
        subscriptions = await subscription_repository.list_for_user(user_id)
        own_ids = {sub.dodo_subscription_id for sub in subscriptions if sub.dodo_subscription_id}
        if not own_ids:
            raise HTTPException(404, INVOICE_NOT_FOUND)
        try:
            payment = await asyncio.to_thread(self.client.payments.retrieve, payment_id)
        except NotFoundError as e:
            raise HTTPException(404, INVOICE_NOT_FOUND) from e
        except Exception as e:
            log.error(
                f"{LogTag.PAYMENT} Error retrieving payment for invoice",
                error_type=type(e).__name__,
                error=str(e),
                user_id=user_id,
                payment_id=payment_id,
            )
            raise HTTPException(502, f"Payment service error: {e!s}") from e
        if getattr(payment, "subscription_id", None) not in own_ids:
            raise HTTPException(404, INVOICE_NOT_FOUND)
        return payment

    async def get_subscription_details(
        self, user_id: str, history_limit: int = PAYMENT_HISTORY_LIMIT
    ) -> SubscriptionDetails:
        """Plan, billing state, and recent charges — the flattened view GAIA reads."""
        if not settings.deployment.enforces_plans:
            return SubscriptionDetails(plan_type=PlanType.PRO, is_subscribed=False)
        subscription, _ = await self._subscription_in_effect(user_id)
        if not subscription:
            # No ACTIVE row: charges still live in Dodo under the latest
            # subscription id, and its status says lapsed/on-hold, not never-paid.
            latest = await subscription_repository.get_latest_for_user(user_id)
            payments = await self.get_payment_history(user_id, history_limit)
            return SubscriptionDetails(
                plan_type=PlanType.FREE,
                is_subscribed=False,
                status=_subscription_status(latest.status) if latest else None,
                payments=payments,
            )

        plan = await self._plan_for_subscription(subscription)
        payments = await self.get_payment_history(user_id, history_limit)
        # Apple's price is its own, in the buyer's currency; the catalogue holds the web's.
        price = _price_paid(subscription) if subscription.seller is Seller.APPLE else None
        charged = price or plan
        billing_cycle = plan.duration if plan else None
        if price:
            billing_cycle = price.billing_cycle

        return SubscriptionDetails(
            plan_type=PlanType.PRO,
            is_subscribed=True,
            status=_subscription_status(subscription.status),
            seller=subscription.seller,
            plan_name=plan.name if plan else None,
            amount=charged.amount if charged else None,
            currency=charged.currency if charged else None,
            billing_cycle=billing_cycle,
            next_billing_date=subscription.next_billing_date,
            cancel_at_next_billing_date=bool(subscription.cancel_at_next_billing_date),
            payments=payments,
        )

    async def get_cached_plan_type(self, user_id: str) -> PlanType:
        """Plan tier, Redis-cached for hot paths; eventually consistent within the TTL.

        Both branches record the tier and where it came from. The gate's entire
        decision is this one value, and a stale cached FREE is indistinguishable
        downstream from a user who really is free — so without plan_source
        the first question of every paywall incident has no answer.
        """
        if not settings.deployment.enforces_plans:
            log.set_ns("payment", plan_type=PlanType.PRO.value, plan_source="unenforced")
            return PlanType.PRO
        cache_key = f"{SUBSCRIPTION_PLAN_CACHE_PREFIX}{user_id}"
        cached = await redis_cache.get(cache_key)
        if isinstance(cached, dict):
            record: _CachedPlanType = cast(_CachedPlanType, cached)
            if record.get("plan_type"):
                cached_plan = PlanType(record["plan_type"])
                log.set_ns("payment", plan_type=cached_plan.value, plan_source="cache")
                return cached_plan

        plan_raw = (await self.get_user_subscription_status(user_id)).plan_type or PlanType.FREE
        # Pydantic v2 coerces str, Enum fields to plain strings; normalize before calling .value
        plan = plan_raw if isinstance(plan_raw, PlanType) else PlanType(plan_raw)
        await redis_cache.set(cache_key, {"plan_type": plan.value}, ttl=SUBSCRIPTION_PLAN_CACHE_TTL)
        log.set_ns("payment", plan_type=plan.value, plan_source="subscription")
        return plan

    async def get_cached_billing_day(self, user_id: str) -> int | None:
        """Return the day of month the user's subscription bills on (None without one), Redis-cached."""
        if not settings.deployment.enforces_plans:
            return None
        cache_key = f"{SUBSCRIPTION_BILLING_DAY_CACHE_PREFIX}{user_id}"
        cached = await redis_cache.get(cache_key)
        if cached is not None:
            return _CachedBillingDay.model_validate(cached).billing_day
        status = await self.get_user_subscription_status(user_id)
        record = _CachedBillingDay(billing_day=_billing_day(status.subscription))
        await redis_cache.set(cache_key, record.model_dump(), ttl=SUBSCRIPTION_PLAN_CACHE_TTL)
        return record.billing_day


payment_service = DodoPaymentService()
