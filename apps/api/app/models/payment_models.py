"""
Payment and subscription related models for Dodo Payments integration.
"""

from datetime import datetime
from enum import Enum, StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.models.document_models import MongoDocument, UserScopedDocument
from app.schemas.common import ResponseModel
from shared.py.analytics.catalog.properties import Identifier


class PlanType(str, Enum):
    """Subscription plan types."""

    FREE = "free"
    PRO = "pro"


class PlanTier(StrEnum):
    """What a catalogue row sells.

    Not PlanType, which is a user's entitlement: Enterprise is quoted by the team,
    never an entitlement a request is gated on. Written by scripts/payment_setup.py.
    """

    FREE = "free"
    PRO = "pro"
    ENTERPRISE = "enterprise"


class PlanDuration(StrEnum):
    """Billing cycle a plan is charged on.

    Closed and repository-owned: the catalogue is written by
    ``scripts/payment_setup.py`` and the web already types the wire field as
    ``"monthly" | "yearly"`` (``apps/web/src/features/pricing/api/pricingApi.ts``).
    """

    MONTHLY = "monthly"
    YEARLY = "yearly"


PAYMENT_RESULT_PATH = "/payment/success"
ONBOARDING_CHECKOUT_RETURN_PATH = "/onboarding?checkout=returned"


class CheckoutSource(StrEnum):
    """Where in the product a checkout was started.

    The server is the single emitter of ``payment:checkout_started``, so the
    attribution the funnel reads has to arrive on the request. Closed and
    repository-owned: it mirrors ``CheckoutSource`` in
    ``apps/web/src/features/pricing/hooks/useDodoPayments.ts``, and a new
    surface adds a member on both sides in the same change.
    """

    PAYWALL_MODAL = "paywall_modal"
    PRICING_CARD = "pricing_card"
    PAYMENT_RETRY = "payment_retry"
    CHECKOUT_RESUME = "checkout_resume"
    ONBOARDING = "onboarding"

    @property
    def return_path(self) -> str:
        """Where Dodo sends the browser after checkout. A checkout started inside
        the onboarding wizard returns to the wizard, which confirms the payment
        in place; every other checkout lands on the standalone result page."""
        if self is CheckoutSource.ONBOARDING:
            return ONBOARDING_CHECKOUT_RETURN_PATH
        return PAYMENT_RESULT_PATH


class SubscriptionStatus(str, Enum):
    """Subscription status with clear definitions."""

    PENDING = "pending"  # Payment link created, waiting for payment
    ACTIVE = "active"  # Active with successful payment
    ON_HOLD = "on_hold"  # Temporarily paused
    CANCELLED = "cancelled"  # Cancelled by user or system
    FAILED = "failed"  # Payment failed
    EXPIRED = "expired"  # Expired subscription


# Request Models
class CreateSubscriptionRequest(BaseModel):
    """Simplified request model for creating a subscription - backend handles security."""

    product_id: Identifier = Field(..., description="Product ID to subscribe to")
    quantity: int = Field(1, description="Quantity of subscriptions")
    discount_code: str | None = Field(
        None, description="Discount code pre-applied on the hosted checkout page"
    )
    # Optional here, required on /checkout-session: this endpoint has bundles
    # already deployed against it, and 422-ing a stale one would cost a real
    # checkout. A null source is honest in the funnel; a rejected sale is not.
    source: CheckoutSource | None = Field(
        None, description="Where in the product this checkout was started"
    )


class CreateCheckoutSessionRequest(BaseModel):
    """Which Pro billing cycle the embedded overlay should check out.

    No product id: GAIA is paid-only with a single paid tier, so the server
    resolves the plan from the catalogue rather than trusting the client with a
    Dodo product id.
    """

    billing_cycle: PlanDuration = Field(
        PlanDuration.MONTHLY, description="Billing cycle of the Pro plan to check out"
    )
    # Required: this path replaced the client-side emitter, so an unattributed
    # checkout would vanish from the funnel entirely rather than land unsplit.
    source: CheckoutSource = Field(
        ..., description="Where in the product this checkout was started"
    )


# Response Models
class PlanResponse(ResponseModel):
    """Response model for subscription plan."""

    id: str = Field(..., description="Plan ID")
    dodo_product_id: str = Field(..., description="Dodo product ID")
    name: str = Field(..., description="Plan name")
    plan_type: PlanTier = Field(..., description="Tier this plan sells")
    description: str | None = Field(None, description="Plan description")
    amount: int = Field(..., description="Plan amount")
    currency: str = Field(..., description="Currency")
    duration: PlanDuration = Field(..., description="Billing duration")
    max_users: int | None = Field(None, description="Maximum users")
    features: list[str] = Field(default_factory=list, description="Features")
    is_active: bool = Field(..., description="Active status")
    created_at: datetime = Field(..., description="Creation timestamp")
    updated_at: datetime = Field(..., description="Update timestamp")


class DiscountCodesResponse(ResponseModel):
    """Coupon codes the clients advertise, each a Dodo discount code or null when unset."""

    founder_letter: str | None = Field(..., description="Code the founder's letter offers")


class CreateSubscriptionResponse(BaseModel):
    """Hosted-checkout session created for a new subscription."""

    # Dodo's checkout-session id, not a subscription id — the subscription only exists
    # once the `subscription.active` webhook arrives. Field name is the wire contract
    # the frontend already reads (apps/web/src/features/pricing/api/pricingApi.ts).
    subscription_id: str = Field(..., description="Dodo checkout session ID")
    payment_link: str | None = Field(None, description="Hosted checkout URL")
    status: str = Field(..., description="Checkout creation status")


class ProCheckout(BaseModel):
    """A resolved Pro plan paired with its hosted checkout session.

    One catalogue resolution backs both, so the price quoted to the user and the
    price behind the link can never disagree — including when the session comes
    from cache and was minted under an earlier catalogue read.
    """

    plan: PlanResponse
    checkout: CreateSubscriptionResponse


class UserSubscriptionStatus(ResponseModel):
    """Response model for user subscription status."""

    user_id: str = Field(..., description="User ID")
    current_plan: PlanResponse | None = Field(default=None, description="Current plan details")
    subscription: "SubscriptionDocument | None" = Field(
        default=None, description="Current subscription"
    )
    is_subscribed: bool = Field(
        default=False, description="Whether user has an active subscription"
    )
    days_remaining: int | None = Field(default=None, description="Days remaining in current period")
    can_upgrade: bool = Field(default=True, description="Whether user can upgrade")
    can_downgrade: bool = Field(default=True, description="Whether user can downgrade")

    has_ever_subscribed: bool = Field(
        default=False,
        description="Whether the user has ever had a subscription, in any status; "
        "separates a lapsed subscriber from one who has never paid",
    )
    latest_subscription: "SubscriptionDocument | None" = Field(
        default=None,
        description="Newest subscription in any status; the recovery surface for "
        "on_hold/failed users, whose active ``subscription`` stays null",
    )

    has_subscription: bool | None = Field(
        default=None, description="Legacy field - use is_subscribed"
    )
    plan_type: PlanType | None = Field(
        default=None, description="Legacy field - check current_plan"
    )
    status: SubscriptionStatus | None = Field(
        default=None, description="Legacy field - check subscription"
    )


# Database Models (Internal)
class PlanDocument(MongoDocument):
    """A subscription plan as stored in the ``subscription_plans`` collection.

    Global (not user-scoped); ``id`` is the stringified Mongo ``_id``. Seeded by
    scripts and read-only in the app, so the base never stamps its timestamps.
    """

    model_config = ConfigDict(extra="ignore")

    dodo_product_id: str | None = None
    name: str
    plan_type: PlanTier
    description: str | None = None
    amount: int
    currency: str
    duration: PlanDuration
    max_users: int | None = None
    features: list[str] = Field(default_factory=list)
    is_active: bool = True
    created_at: datetime
    updated_at: datetime


class PlanUpdate(BaseModel):
    """Typed ``$set`` fields for a plan row (admin/seed edits)."""

    model_config = ConfigDict(extra="forbid")

    is_active: bool | None = None


class SubscriptionDocument(MongoDocument):
    """A subscription as stored in the ``subscriptions`` collection.

    Global (webhook updates key on ``dodo_subscription_id`` with no user in scope);
    ``user_id`` is a plain field. ``id`` is the stringified Mongo ``_id`` — kept so
    the status endpoint returns the same id it did before the repository.
    ``extra="allow"`` preserves the many Dodo billing fields verbatim in responses.
    """

    model_config = ConfigDict(extra="allow")

    dodo_subscription_id: str
    user_id: str
    customer_id: str | None = None
    product_id: str | None = None
    status: str = "pending"
    quantity: int | None = None
    #: Dodo billing fields the web reads off the status endpoint.
    currency: str | None = None
    payment_frequency_interval: str | None = None
    recurring_pre_tax_amount: int | None = None
    cancel_at_next_billing_date: bool | None = None
    #: The ISO strings Dodo sends, stored verbatim (see ``SubscriptionUpdate``).
    next_billing_date: str | None = None
    previous_billing_date: str | None = None
    cancelled_at: str | None = None
    #: When, by Dodo's clock, the last applied event happened. The reducer
    #: refuses anything older, so a redelivery that arrives late cannot undo a
    #: newer state (``app/services/payments/subscription_events.py``).
    last_event_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SubscriptionUpdate(BaseModel):
    """Typed ``$set`` fields for a subscription.

    Covers every field the Dodo subscription webhooks write. Types mirror
    ``DodoSubscriptionData`` (``app/models/webhook_models.py``), which is where
    these values come from — the billing dates are the ISO **strings** Dodo
    sends and are stored verbatim, not parsed to ``datetime``.

    ``validate_assignment`` because the renewal handler sets the billing dates by
    assignment, only when the event carries them. Without it assignment neither
    validates nor coerces, so a wrong-typed value would reach Mongo's ``$set``
    unchecked — the same gap ``ReminderUpdate`` carries a flag for.
    """

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    status: str | None = None
    customer_id: str | None = None
    product_id: str | None = None
    quantity: int | None = None
    recurring_pre_tax_amount: int | None = None
    next_billing_date: str | None = None
    previous_billing_date: str | None = None
    cancelled_at: str | None = None
    cancel_at_next_billing_date: bool | None = None
    last_event_at: datetime | None = None


class CheckoutSessionDocument(UserScopedDocument):
    """A Dodo checkout session created for a user, recorded at checkout time.

    The result page resolves what a user bought through this record when the
    ``subscription.active`` webhook has not landed yet (the
    webhook-vs-redirect race): the Dodo session id is the stable reference
    Dodo can answer for before a subscription row exists.
    """

    session_id: str
    product_id: str | None = None
    created_at: datetime | None = None


class ProcessedWebhookDocument(MongoDocument):
    """An idempotency record in the ``processed_webhooks`` collection.

    Keyed by the business ``webhook_id`` (a unique index enforces
    once-only processing). ``processed_at`` carries a 30-day TTL (see indexes).
    """

    model_config = ConfigDict(extra="ignore")

    webhook_id: str
    event_type: str | None = None
    status: str | None = None
    message: str | None = None
    payment_id: str | None = None
    subscription_id: str | None = None
    processed_at: datetime | None = None


class ProcessedWebhookUpdate(BaseModel):
    """The outcome written onto a claimed webhook once its handler has run."""

    model_config = ConfigDict(extra="forbid")

    status: str | None = None
    message: str | None = None
    payment_id: str | None = None
    subscription_id: str | None = None


class VerifyPaymentRequest(BaseModel):
    """The subscription Dodo handed back on its return URL, when it did.

    Purely a hint — the client controls it, so the server asks Dodo what the id
    really is and whether it belongs to the caller before acting on it.
    """

    model_config = ConfigDict(extra="forbid")

    subscription_id: str | None = None


class PaymentVerificationResponse(BaseModel):
    payment_completed: bool
    subscription_id: str | None = None
    message: str


class PaymentHistoryEntry(BaseModel):
    """One charge from Dodo's payment ledger, flattened for display.

    Dodo is the ledger — nothing local records individual charges — so these are
    read live from ``payments.list`` rather than a collection.
    """

    payment_id: str
    status: str | None = None
    amount: int = Field(..., description="Charged amount in the currency's minor unit")
    currency: str
    created_at: datetime
    payment_method: str | None = None


class CustomerPortalLink(ResponseModel):
    """A hosted Dodo portal session: invoices, payment method, cancel, reactivation."""

    url: str = Field(..., description="Dodo customer portal URL")


class SubscriptionDetails(BaseModel):
    """Everything GAIA needs to answer 'what am I on, and what have I paid?'.

    ``UserSubscriptionStatus`` is the frontend's shape and carries raw Mongo/plan
    dicts; this is the flattened, typed view the agent reads.
    """

    plan_type: PlanType
    is_subscribed: bool
    status: SubscriptionStatus | None = None
    plan_name: str | None = None
    #: Plan price in the currency's minor unit, matching Dodo's wire format.
    amount: int | None = None
    currency: str | None = None
    billing_cycle: PlanDuration | None = None
    next_billing_date: str | None = None
    cancel_at_next_billing_date: bool = False
    payments: list[PaymentHistoryEntry] = Field(default_factory=list)
