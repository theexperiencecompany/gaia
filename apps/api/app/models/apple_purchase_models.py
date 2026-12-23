"""What GAIA keeps of Apple's signed purchase data, in GAIA's own terms."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.models.field_types import CurrencyCode, Int32, NonBlankStr
from app.models.payment_models import CheckoutSource, PlanDuration, SubscriptionStatus
from app.schemas.common import ResponseModel


class ApplePurchase(BaseModel):
    """One Apple subscription as Apple last signed it."""

    model_config = ConfigDict(frozen=True)

    #: Stays the same across renewals, plan changes and buying again.
    original_transaction_id: NonBlankStr
    #: This period's charge.
    transaction_id: NonBlankStr
    product_id: NonBlankStr
    status: SubscriptionStatus
    account_token: UUID | None
    #: What the buyer pays each period, in the currency's minor unit.
    price_amount: Int32
    currency: CurrencyCode
    #: Seats, which a business can buy several of; everyone else buys one.
    quantity: Int32
    period_start: AwareDatetime
    period_end: AwareDatetime
    #: Shared by a family member, not bought by this person.
    is_family_shared: bool
    #: Made in Apple's sandbox or Xcode: nobody was charged.
    is_test: bool
    #: When Apple signed this, which is what orders two reports of one subscription.
    signed_at: AwareDatetime


class AppleRenewal(BaseModel):
    """What Apple will do when the period ends."""

    model_config = ConfigDict(frozen=True)

    will_renew: bool
    #: The product the next period is on; differs from the current one after a plan change.
    next_product_id: str | None
    #: A failed charge keeps Pro until then.
    grace_until: datetime | None


class AppleNoticeKind(StrEnum):
    """The notifications that name a moment in a subscription; every other one only updates it."""

    SUBSCRIBED = "SUBSCRIBED"
    RENEWED = "DID_RENEW"
    OTHER = "other"


class AppleNotification(BaseModel):
    """One App Store server notification, verified."""

    model_config = ConfigDict(frozen=True)

    #: The same on every retry of one notification.
    notification_id: NonBlankStr
    #: Apple's type and subtype, as "DID_RENEW.BILLING_RECOVERY".
    event_type: NonBlankStr
    kind: AppleNoticeKind
    #: None for a notification about no subscription, such as Apple's test one.
    purchase: ApplePurchase | None
    renewal: AppleRenewal | None


class PrepareApplePurchaseRequest(BaseModel):
    """What the user chose before Apple's sheet opens."""

    billing_cycle: PlanDuration = Field(..., description="Billing cycle to buy")
    source: CheckoutSource = Field(..., description="Where in the app the purchase was started")


class PreparedApplePurchase(ResponseModel):
    """What the phone hands Apple to buy Pro for this user."""

    product_id: str = Field(..., description="App Store product to buy")
    account_token: UUID = Field(..., description="Names the buyer to Apple; pass it unchanged")


class RecordApplePurchaseRequest(BaseModel):
    """A purchase as the phone holds it."""

    signed_transaction: str = Field(..., description="The transaction Apple signed (JWS)")


class ApplePurchaseOutcome(StrEnum):
    """What a purchase did for the signed-in user."""

    ACTIVE = "active"
    NOT_ACTIVE = "not_active"
    BELONGS_TO_OTHER_ACCOUNT = "belongs_to_other_account"


class ApplePurchaseResponse(ResponseModel):
    """Whether a purchase unlocked Pro for the signed-in user, and who has it if not."""

    outcome: ApplePurchaseOutcome = Field(..., description="What the purchase did for this user")
    other_account: str | None = Field(
        default=None, description="Masked email of the account that has it"
    )


class AppleWebhookPayload(BaseModel):
    """The body Apple posts: one signed payload."""

    signedPayload: str
