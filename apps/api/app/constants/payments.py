"""Payment and billing constants."""

from datetime import timedelta
from enum import StrEnum
from typing import Final, Literal

# How many charges a payment-history read returns. Deep history belongs in the
# billing portal; the agent only ever needs "what have I been charged lately".
PAYMENT_HISTORY_LIMIT = 10

# How many recent checkout sessions payment verification asks Dodo about. It
# scans, not just the newest, because every paywall block mints a fresh session
# so the paid one is often buried under later ones; the scan stops at the first paid session.
CHECKOUT_SESSION_SCAN_LIMIT = 10

# How long a lifecycle webhook for a subscription GAIA has no row for is still
# retried; subscription.active is a separate delivery that may just be behind.
# Past this age it is not coming, and redelivery only masks that.
WEBHOOK_ROW_WAIT_MAX = timedelta(hours=1)

# The ledger message of a subscription delivery the reducer found already applied;
# analytics reconciliation reads it to leave out deliveries that changed nothing.
SUBSCRIPTION_UNCHANGED_MESSAGE = "Subscription already in this state"


class SubscriptionWorkflowSync(StrEnum):
    """Which way a billing change moves the user's automation.

    RESUME_PAUSED resumes the reminders and tracked todos the paywall paused; the
    other two move workflows.

        Here rather than beside the service functions it selects between: the
        webhook reducer names a direction in the outbox row it writes, and importing it
        from the workflow stack would recreate the cycle that stack is already
        deferred around.
    """

    PAUSE = "pause"
    RESUME = "resume"
    RESUME_PAUSED = "resume_paused"


# What GAIA may say in the phone app about paying for Pro. Apple forbids pointing at any other way
# to buy, and saying there is none would be untrue.
PHONE_PURCHASE_RULE = (
    "This user is in the phone app: never quote a web price, send a payment link or mention the "
    "website for paying. If they ask about other ways to buy, say you can't go into other ways "
    "to buy from inside the app. Never say there is no other way."
)

#: Why GAIA cannot cancel or bill a subscription Apple sold.
SOLD_BY_APPLE_MESSAGE = "Apple manages this subscription. Change or cancel it with Apple."

NOT_IN_A_GROUP = (
    "This is a group chat, and that is private to the user. Tell them to ask you in a direct chat, "
    "or to open Billing in GAIA's settings."
)
NO_USER_MESSAGE = "Could not identify the user, so their billing state is unavailable."

#: What the billing tools say where no plan is sold (a self-hosted server).
NO_PLANS_HERE_MESSAGE = (
    "Everything is included on this server: there is no plan to buy and nothing to pay for."
)

#: Everything a checkout opened outside production prefills. The country
#: matters: Dodo's test card (4242 4242 4242 4242) is a US Visa, and the
#: Indian rail (chosen by the developer's IP) declines it.
DODO_TEST_MODE_BILLING_ADDRESS: dict[str, str] = {
    "country": "US",
    "street": "548 Market St",
    "city": "San Francisco",
    "state": "CA",
    "zipcode": "94104",
}
DODO_TEST_MODE_PHONE_NUMBER = "+14155550123"

#: The hosted checkout's theme; the overlay SDK's own theme options are deprecated and ignored.
DODO_CHECKOUT_THEME: Literal["dark"] = "dark"

#: ISO 4217 minor-unit exponents that are not 2: a Dodo amount is in the
#: currency's smallest unit, so 1000 is ¥1000 but 10.00 USD and 1.000 KWD.
ISO_4217_DEFAULT_EXPONENT = 2
ISO_4217_EXPONENTS: dict[str, int] = {
    **dict.fromkeys(
        (
            "BIF",
            "CLP",
            "DJF",
            "GNF",
            "ISK",
            "JPY",
            "KMF",
            "KRW",
            "PYG",
            "RWF",
            "UGX",
            "UYI",
            "VND",
            "VUV",
            "XAF",
            "XOF",
            "XPF",
        ),
        0,
    ),
    **dict.fromkeys(("BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"), 3),
    **dict.fromkeys(("CLF", "UYW"), 4),
}

# A Pro grant made outside Dodo (dev seeding, grant_pro_access.py): its
# dodo_subscription_id is this prefix plus the user id, so it is recognisable.
DEV_SUBSCRIPTION_PREFIX = "dev_"
DEV_PRO_PRODUCT_ID = "dev_pro_product"
DEV_PRO_TERM_DAYS = 365


# The state a delivery's idempotency record carries between "claimed" and an
# outcome. A record left in it means the handler died mid-flight.
ClaimedStatus = Literal["processing"]
CLAIMED_STATUS: Final[ClaimedStatus] = "processing"

#: How long a delivery's idempotency record is kept: past Dodo's retry window, a
#: redelivery of the same id can no longer arrive.
PROCESSED_WEBHOOK_RETENTION: Final = timedelta(days=30)
#: How long a claim that never got an outcome is kept: Dodo's eight attempts span
#: about 27.5h, so one still claimed at 48h is never coming back.
CLAIMED_WEBHOOK_RETENTION: Final = timedelta(hours=48)
