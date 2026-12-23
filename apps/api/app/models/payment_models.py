"""
Payment and subscription related models for Dodo Payments integration.
"""

from datetime import UTC, datetime
from enum import Enum, StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.constants.payments import ClaimedStatus
from app.models.document_models import Document, StoredDocument, UserScopedDocument
from app.models.field_types import CurrencyCode, Int32, Int64, NonBlankStr
from app.models.webhook_models import WebhookProcessingStatus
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
# Where Dodo sends a visitor who paid before having an account: they sign up there.
GUEST_CHECKOUT_RETURN_PATH = "/welcome"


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
    DEMO = "demo"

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
class PlanDocument(StoredDocument):
    """A subscription plan as stored in the subscription_plans table.

    Global (not user-scoped); id is the row id. Seeded by scripts/payment_setup.py and
    read-only in the app.
    """

    model_config = ConfigDict(extra="ignore")

    dodo_product_id: str | None = None
    name: str
    plan_type: PlanTier
    description: str | None = None
    amount: Int32
    currency: CurrencyCode
    duration: PlanDuration
    max_users: Int32 | None = None
    features: list[str] = Field(default_factory=list)
    is_active: bool = True
    created_at: datetime
    updated_at: datetime


class PlanUpdate(BaseModel):
    """The fields a plan write sets: the seed script's reconcile and retire."""

    model_config = ConfigDict(extra="forbid")

    dodo_product_id: str | None = None
    plan_type: PlanTier | None = None
    description: str | None = None
    amount: Int32 | None = None
    currency: CurrencyCode | None = None
    max_users: Int32 | None = None
    features: list[str] | None = None
    is_active: bool | None = None


class SubscriptionDocument(StoredDocument):
    """A subscription as stored in the subscriptions table.

    Global (webhook updates key on dodo_subscription_id with no user in scope); user_id is a
    plain field. id is the row id the status endpoint has always returned. Every field Dodo
    hands the reducer that GAIA keeps is declared here, since a table stores no undeclared field.
    """

    dodo_subscription_id: NonBlankStr
    user_id: str
    customer_id: str | None = None
    product_id: str | None = None
    status: SubscriptionStatus = SubscriptionStatus.PENDING
    quantity: Int32 | None = None
    #: Dodo billing fields the web reads off the status endpoint.
    currency: CurrencyCode | None = None
    payment_frequency_interval: str | None = None
    payment_frequency_count: Int32 | None = None
    subscription_period_interval: str | None = None
    subscription_period_count: Int32 | None = None
    recurring_pre_tax_amount: Int32 | None = None
    cancel_at_next_billing_date: bool = False
    next_billing_date: datetime | None = None
    previous_billing_date: datetime | None = None
    cancelled_at: datetime | None = None
    #: When, by Dodo's clock, the last applied event happened. The reducer
    #: refuses anything older, so a redelivery that arrives late cannot undo a
    #: newer state (``app/services/payments/subscription_events.py``).
    last_event_at: datetime | None = None
    #: The Dodo discount the subscription was bought or renewed with.
    discount_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None


class SubscriptionUpdate(BaseModel):
    """The fields a subscription write sets.

    Covers every field the Dodo subscription webhooks write. Types mirror
    ``DodoSubscriptionData`` (``app/models/webhook_models.py``), which is where
    these values come from.

    ``validate_assignment`` because the renewal handler sets the billing dates by
    assignment, only when the event carries them. Without it assignment neither
    validates nor coerces, so a wrong-typed value would reach the write
    unchecked — the same gap ``ReminderUpdate`` carries a flag for.
    """

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    status: SubscriptionStatus | None = None
    customer_id: str | None = None
    product_id: str | None = None
    quantity: Int32 | None = None
    recurring_pre_tax_amount: Int32 | None = None
    next_billing_date: datetime | None = None
    previous_billing_date: datetime | None = None
    cancelled_at: datetime | None = None
    cancel_at_next_billing_date: bool | None = None
    last_event_at: datetime | None = None
    discount_id: str | None = None


class CheckoutSessionDocument(UserScopedDocument):
    """A Dodo checkout session created for a user, recorded at checkout time.

    The result page resolves what a user bought through this record when the
    ``subscription.active`` webhook has not landed yet (the
    webhook-vs-redirect race): the Dodo session id is the stable reference
    Dodo can answer for before a subscription row exists.
    """

    session_id: NonBlankStr
    product_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ProcessedWebhookDocument(Document):
    """An idempotency record in the processed_webhooks table.

    Keyed by the business webhook_id, which is UNIQUE: the once-only guarantee. processed_at
    anchors the 30-day retention.
    """

    model_config = ConfigDict(extra="ignore")

    webhook_id: NonBlankStr
    event_type: str
    status: WebhookProcessingStatus | ClaimedStatus
    message: str | None = None
    payment_id: str | None = None
    subscription_id: str | None = None
    processed_at: datetime
    user_id: str | None = None
    amount_minor: Int64 | None = None
    currency: CurrencyCode | None = None
    error_code: str | None = None
    occurred_at: datetime | None = None


class ProcessedWebhookUpdate(BaseModel):
    """The outcome written onto a claimed webhook once its handler has run.

    user_id names the paying account when it still exists; amount_minor and currency are set
    by payment events only. No card data and no customer email ever reach this record.
    """

    model_config = ConfigDict(extra="forbid")

    status: WebhookProcessingStatus | None = None
    message: str | None = None
    payment_id: str | None = None
    subscription_id: str | None = None
    user_id: str | None = None
    amount_minor: Int64 | None = None
    currency: CurrencyCode | None = None
    error_code: str | None = None
    occurred_at: datetime | None = None


class VerifyPaymentRequest(BaseModel):
    """The subscription Dodo handed back on its return URL, when it did.

    Purely a hint — the client controls it, so the server asks Dodo what the id
    really is and whether it belongs to the caller before acting on it.
    """

    model_config = ConfigDict(extra="forbid")

    subscription_id: str | None = None


class GuestCheckoutResponse(ResponseModel):
    """A checkout minted for a visitor with no account, and the token that claims it."""

    checkout_session_id: str = Field(..., description="Dodo checkout session ID")
    checkout_url: str = Field(..., description="Hosted checkout URL")
    claim_token: str = Field(
        ...,
        description="Shown once; the browser keeps it and sends it to the claim after sign-up",
    )


class ClaimGuestCheckoutRequest(BaseModel):
    """Proof that the signed-in user is the visitor who paid for this checkout."""

    checkout_session_id: str | None = Field(
        None,
        min_length=1,
        description="Dodo checkout session ID; absent when claiming from the emailed link",
    )
    claim_token: str = Field(
        ..., min_length=1, description="The token guest checkout returned, or the emailed link's"
    )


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

    ``UserSubscriptionStatus`` is the frontend's shape and carries raw plan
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
    next_billing_date: datetime | None = None
    cancel_at_next_billing_date: bool = False
    payments: list[PaymentHistoryEntry] = Field(default_factory=list)
