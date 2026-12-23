"""Verify what Apple signed and read it into GAIA's purchase models.

Apple signs every purchase and notification with a certificate chain that ends at its root,
so a payload that verifies is Apple's word whoever delivered it. One Apple made for another
app, or for an environment this deployment does not accept, is refused like a forged one.
"""

from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Final, TypeVar

from appstoreserverlibrary.models.AutoRenewStatus import AutoRenewStatus
from appstoreserverlibrary.models.Environment import Environment
from appstoreserverlibrary.models.InAppOwnershipType import InAppOwnershipType
from appstoreserverlibrary.models.JWSRenewalInfoDecodedPayload import JWSRenewalInfoDecodedPayload
from appstoreserverlibrary.models.JWSTransactionDecodedPayload import JWSTransactionDecodedPayload
from appstoreserverlibrary.models.Status import Status
from appstoreserverlibrary.signed_data_verifier import (
    SignedDataVerifier,
    VerificationException,
    VerificationStatus,
)
import jwt
from pydantic import BaseModel, ValidationError

from app.config.settings import settings
from app.constants.apple_purchases import APPLE_BUNDLE_ID, APPLE_DEV_BUNDLE_ID
from app.models.apple_purchase_models import (
    AppleNoticeKind,
    AppleNotification,
    ApplePurchase,
    AppleRenewal,
)
from app.models.payment_models import SubscriptionStatus
from app.utils.money import milliunits_to_minor

_ROOT_CERTIFICATE: Final = Path(__file__).with_name("AppleRootCA-G3.cer")

_T = TypeVar("_T")

#: Apple's own reading of a subscription, in GAIA's statuses. A grace period keeps Pro.
_STATUS: Final[dict[Status, SubscriptionStatus]] = {
    Status.ACTIVE: SubscriptionStatus.ACTIVE,
    Status.BILLING_GRACE_PERIOD: SubscriptionStatus.ACTIVE,
    Status.BILLING_RETRY: SubscriptionStatus.ON_HOLD,
    Status.EXPIRED: SubscriptionStatus.EXPIRED,
    Status.REVOKED: SubscriptionStatus.CANCELLED,
}


class AppleSignatureError(ValueError):
    """The payload is not Apple's word about this app: forged, altered, or meant for another."""


class AppleVerificationUnavailable(RuntimeError):
    """Apple's certificate status could not be checked now; the same payload may verify later."""


def _root_certificates() -> list[bytes]:
    return [_ROOT_CERTIFICATE.read_bytes()]


class _Claims(BaseModel):
    """The two claims that choose a verifier; a notification carries them one level down."""

    environment: str | None = None
    bundleId: str | None = None
    data: "_Claims | None" = None


@cache
def _verifier(environment: Environment, bundle_id: str) -> SignedDataVerifier:
    return SignedDataVerifier(
        _root_certificates(),
        # Ask Apple whether the signing certificate was revoked.
        enable_online_checks=True,
        environment=environment,
        bundle_id=bundle_id,
        app_apple_id=settings.APPLE_APP_ID,
    )


def _claims(signed: str) -> _Claims:
    """Read a payload before it is trusted, only to choose the verifier that then checks it."""
    try:
        claims = _Claims.model_validate(jwt.decode(signed, options={"verify_signature": False}))
    except (jwt.InvalidTokenError, ValidationError) as error:
        raise AppleSignatureError("not a signed payload") from error
    return claims.data or claims


def _verifier_for(signed: str) -> SignedDataVerifier:
    """Choose the verifier for the environment and app a payload names, if this deployment accepts them."""
    claims = _claims(signed)
    if settings.APPLE_APP_ID is None:
        raise AppleSignatureError("Apple purchases are not set up on this deployment")
    accepted = {Environment.PRODUCTION.value, Environment.SANDBOX.value}
    bundles = {APPLE_BUNDLE_ID}
    if settings.deployment.dev_tools:
        # The library does not check an Xcode payload's signature: anyone can write one.
        accepted.add(Environment.XCODE.value)
        bundles.add(APPLE_DEV_BUNDLE_ID)
    if claims.environment not in accepted or claims.bundleId not in bundles:
        raise AppleSignatureError("signed for an app or environment this deployment refuses")
    return _verifier(Environment(claims.environment), claims.bundleId)


def _refusal(error: VerificationException) -> Exception:
    if error.status is VerificationStatus.RETRYABLE_VERIFICATION_FAILURE:
        return AppleVerificationUnavailable("Apple's certificate check did not answer")
    return AppleSignatureError(f"verification failed: {error.status.name}")


def _present(value: _T | None, name: str) -> _T:
    if value is None:
        raise ValueError(f"Apple's payload has no {name}")
    return value


def _at(milliseconds: int | None, name: str) -> datetime:
    return datetime.fromtimestamp(_present(milliseconds, name) / 1000, UTC)


def _status_by_clock(
    transaction: JWSTransactionDecodedPayload, now: datetime
) -> SubscriptionStatus:
    """Read the status off a purchase alone, which carries no status of its own."""
    if transaction.revocationDate is not None:
        return SubscriptionStatus.CANCELLED
    if _at(transaction.expiresDate, "expiresDate") <= now:
        return SubscriptionStatus.EXPIRED
    return SubscriptionStatus.ACTIVE


def _purchase(
    transaction: JWSTransactionDecodedPayload, status: SubscriptionStatus
) -> ApplePurchase:
    currency = _present(transaction.currency, "currency")
    return ApplePurchase(
        original_transaction_id=_present(
            transaction.originalTransactionId, "originalTransactionId"
        ),
        transaction_id=_present(transaction.transactionId, "transactionId"),
        product_id=_present(transaction.productId, "productId"),
        status=status,
        account_token=transaction.appAccountToken,
        price_amount=milliunits_to_minor(_present(transaction.price, "price"), currency),
        currency=currency,
        period_start=_at(transaction.purchaseDate, "purchaseDate"),
        period_end=_at(transaction.expiresDate, "expiresDate"),
        is_family_shared=transaction.inAppOwnershipType is InAppOwnershipType.FAMILY_SHARED,
        is_test=transaction.environment is not Environment.PRODUCTION,
        signed_at=_at(transaction.signedDate, "signedDate"),
    )


def _renewal(info: JWSRenewalInfoDecodedPayload, status: Status) -> AppleRenewal:
    in_grace = status is Status.BILLING_GRACE_PERIOD
    return AppleRenewal(
        will_renew=info.autoRenewStatus is AutoRenewStatus.ON,
        next_product_id=info.autoRenewProductId,
        grace_until=_at(info.gracePeriodExpiresDate, "gracePeriodExpiresDate")
        if in_grace
        else None,
    )


def read_purchase(signed_transaction: str, now: datetime) -> ApplePurchase:
    """Verify a purchase a phone handed over; its status is read off its dates at now.

    Raises AppleSignatureError when it is not Apple's, AppleVerificationUnavailable when that
    cannot be told yet, and ValueError when Apple signed it without a field GAIA needs.
    """
    verifier = _verifier_for(signed_transaction)
    try:
        transaction = verifier.verify_and_decode_transaction(signed_transaction)
    except VerificationException as error:
        raise _refusal(error) from error
    return _purchase(transaction, _status_by_clock(transaction, now))


def read_notification(signed_payload: str) -> AppleNotification:
    """Verify an App Store server notification and the purchase and renewal signed inside it.

    Raises as read_purchase does. The status is Apple's own, not the notification's name.
    """
    verifier = _verifier_for(signed_payload)
    try:
        notice = verifier.verify_and_decode_notification(signed_payload)
        data = notice.data
        transaction = (
            verifier.verify_and_decode_transaction(data.signedTransactionInfo)
            if data and data.signedTransactionInfo
            else None
        )
        renewal = (
            verifier.verify_and_decode_renewal_info(data.signedRenewalInfo)
            if data and data.signedRenewalInfo
            else None
        )
    except VerificationException as error:
        raise _refusal(error) from error

    name = _present(notice.rawNotificationType, "notificationType")
    status = data.status if data else None
    return AppleNotification(
        notification_id=_present(notice.notificationUUID, "notificationUUID"),
        event_type=f"{name}.{notice.rawSubtype}" if notice.rawSubtype else name,
        kind=AppleNoticeKind(name) if name in set(AppleNoticeKind) else AppleNoticeKind.OTHER,
        purchase=_purchase(transaction, _STATUS[status]) if transaction and status else None,
        renewal=_renewal(renewal, status) if renewal and status else None,
    )
