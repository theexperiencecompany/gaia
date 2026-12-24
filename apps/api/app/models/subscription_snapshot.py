"""One seller's report of a subscription, in the terms GAIA's billing writer reads."""

from pydantic import AwareDatetime, BaseModel, ConfigDict


class SubscriptionSnapshot(BaseModel):
    """What a seller says a subscription is; a field it did not report is None and changes nothing."""

    model_config = ConfigDict(frozen=True)

    subscription_id: str
    product_id: str
    #: The GAIA user the purchase names, when it names one.
    user_id: str | None
    #: Who paid, to find the owner of a purchase that names nobody.
    payer_email: str | None
    customer_id: str
    quantity: int
    currency: str
    recurring_pre_tax_amount: int
    payment_frequency_count: int
    payment_frequency_interval: str
    subscription_period_count: int
    subscription_period_interval: str
    next_billing_date: AwareDatetime | None
    previous_billing_date: AwareDatetime | None
    #: Whether it ends at the period's end instead of renewing.
    cancel_at_next_billing_date: bool | None
    cancelled_at: AwareDatetime | None
    discount_id: str | None
