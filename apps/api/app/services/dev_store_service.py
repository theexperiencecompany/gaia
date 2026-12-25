"""The pretend App Store of a test server: it signs purchases nobody pays for.

It holds the key of the certificate APPLE_LOCAL_STORE_CERTIFICATE names, so what it signs goes
through the real check and the real billing code as a test purchase. The key is a development
override: settings refuse to load with it anywhere else.
"""

from base64 import b64decode
from datetime import datetime
import time
from typing import Final
from uuid import UUID, uuid4

from appstoreserverlibrary.models.Environment import Environment
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePrivateKey
from cryptography.hazmat.primitives.serialization import load_der_private_key
import jwt

from app.config.settings import settings
from app.constants.apple_purchases import APPLE_DEV_BUNDLE_ID
from app.db.repositories.subscriptions import subscription_repository
from app.models.payment_models import PlanDuration, Seller, SubscriptionDocument, SubscriptionStatus
from app.schemas.dev_schemas import PretendProduct, PretendPurchase
from app.services.payments.apple.account_token import account_token, user_id_of
from app.services.payments.apple.products import APPLE_PLAN_OF_PRODUCT, APPLE_PRODUCT_IDS
from app.utils.errors import create_error

STORE_PRODUCTS: Final[dict[PlanDuration, PretendProduct]] = {
    PlanDuration.MONTHLY: PretendProduct(
        id=APPLE_PRODUCT_IDS[PlanDuration.MONTHLY],
        display_price="$33.99",
        price=33.99,
        currency="USD",
    ),
    PlanDuration.YEARLY: PretendProduct(
        id=APPLE_PRODUCT_IDS[PlanDuration.YEARLY],
        display_price="$339.99",
        price=339.99,
        currency="USD",
    ),
}
_DAY_MS: Final = 24 * 60 * 60 * 1000
_PERIOD_MS: Final = {PlanDuration.MONTHLY: 30 * _DAY_MS, PlanDuration.YEARLY: 365 * _DAY_MS}
#: Apple's number for a subscription that ran out.
_EXPIRED: Final = 2
#: Apple's own ids are numbers of about this length.
_ID_DIGITS: Final = 15


def _now_ms() -> int:
    return int(time.time() * 1000)


def _ms(at: datetime) -> int:
    return int(at.timestamp() * 1000)


def _new_id() -> str:
    return str(uuid4().int)[:_ID_DIGITS]


def _sign(payload: dict[str, object]) -> str:
    if settings.APPLE_LOCAL_STORE_KEY is None:
        raise create_error(
            message="This server has no pretend App Store",
            fix="Run scripts/dev/phone-test-server.sh, which makes APPLE_LOCAL_STORE_KEY",
            status_code=503,
            code="pretend_store_not_set_up",
        )
    key = load_der_private_key(b64decode(settings.APPLE_LOCAL_STORE_KEY), password=None)
    if not isinstance(key, EllipticCurvePrivateKey):
        raise ValueError("APPLE_LOCAL_STORE_KEY does not hold an elliptic curve key")
    return jwt.encode(payload, key, algorithm="ES256")


def _signed_transaction(
    original_id: str, product_id: str, token: UUID, *, starts: int, ends: int
) -> PretendPurchase:
    transaction_id = _new_id()
    product = STORE_PRODUCTS[APPLE_PLAN_OF_PRODUCT[product_id]]
    return PretendPurchase(
        id=transaction_id,
        signed=_sign(
            {
                "originalTransactionId": original_id,
                "transactionId": transaction_id,
                "bundleId": APPLE_DEV_BUNDLE_ID,
                "productId": product_id,
                "purchaseDate": starts,
                "expiresDate": ends,
                "appAccountToken": str(token),
                "environment": Environment.XCODE.value,
                "price": round(product.price * 1000),
                "currency": product.currency,
                "signedDate": _now_ms(),
            }
        ),
    )


async def _bought_by(user_id: str) -> SubscriptionDocument | None:
    """Return what this person's store account bought; Apple keeps one subscription for each."""
    for subscription in await subscription_repository.list_for_user(user_id):
        if subscription.seller is Seller.APPLE:
            return subscription
    return None


async def sell(product_id: str, token: UUID) -> PretendPurchase:
    """Sign a purchase that starts now; buying again continues the buyer's subscription, as with Apple."""
    if product_id not in APPLE_PLAN_OF_PRODUCT:
        raise create_error(
            message=f"The store does not sell {product_id!r}",
            fix="Buy a product GET /dev/store/products lists",
            status_code=400,
            code="unknown_product",
        )
    buyer = user_id_of(token)
    before = await _bought_by(buyer) if buyer else None
    now = _now_ms()
    return _signed_transaction(
        before.seller_id if before else _new_id(),
        product_id,
        token,
        starts=now,
        ends=now + _PERIOD_MS[APPLE_PLAN_OF_PRODUCT[product_id]],
    )


async def owned_purchases(user_id: str) -> list[PretendPurchase]:
    """Sign again the active purchase of the store account that belongs to user_id, if any."""
    bought = await _bought_by(user_id)
    if bought is None or bought.status != SubscriptionStatus.ACTIVE:
        return []
    starts, ends = bought.previous_billing_date, bought.next_billing_date
    if bought.product_id is None or starts is None or ends is None:
        raise ValueError("an Apple subscription was recorded without its product or period")
    return [
        _signed_transaction(
            bought.seller_id,
            bought.product_id,
            account_token(user_id),
            starts=_ms(starts),
            ends=_ms(ends),
        )
    ]


def ended_notice(original_id: str, user_id: str) -> str:
    """Sign the store's word that a monthly subscription has just run out."""
    now = _now_ms()
    return _sign(
        {
            "notificationType": "EXPIRED",
            "notificationUUID": str(uuid4()),
            "data": {
                "environment": Environment.XCODE.value,
                "bundleId": APPLE_DEV_BUNDLE_ID,
                "status": _EXPIRED,
                "signedTransactionInfo": _signed_transaction(
                    original_id,
                    APPLE_PRODUCT_IDS[PlanDuration.MONTHLY],
                    account_token(user_id),
                    starts=now - _PERIOD_MS[PlanDuration.MONTHLY],
                    ends=now,
                ).signed,
            },
        }
    )
