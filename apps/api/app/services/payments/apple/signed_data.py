"""Verify what Apple signed and read it into GAIA's purchase models.

Apple signs every purchase and notification with a certificate chain that ends at its root,
so a payload that verifies is Apple's word whoever delivered it. One Apple made for another
app, or for an environment this deployment does not accept, is refused like a forged one.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Final, TypeVar

from appstoreserverlibrary.models.AutoRenewStatus import AutoRenewStatus
from appstoreserverlibrary.models.Environment import Environment
from appstoreserverlibrary.models.InAppOwnershipType import InAppOwnershipType
from appstoreserverlibrary.models.JWSRenewalInfoDecodedPayload import JWSRenewalInfoDecodedPayload
from appstoreserverlibrary.models.JWSTransactionDecodedPayload import JWSTransactionDecodedPayload
from appstoreserverlibrary.models.ResponseBodyV2DecodedPayload import ResponseBodyV2DecodedPayload
from appstoreserverlibrary.models.Status import Status
from appstoreserverlibrary.signed_data_verifier import (
    SignedDataVerifier,
    VerificationException,
    VerificationStatus,
)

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

#: Apple signed it, but not for the app or environment the verifier was made for.
_MEANT_FOR_ANOTHER: Final = frozenset(
    {VerificationStatus.INVALID_ENVIRONMENT, VerificationStatus.INVALID_APP_IDENTIFIER}
)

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


class ApplePayloadUnreadable(ValueError):
    """Apple signed it, without something GAIA needs to act on it."""


class AppleVerificationUnavailable(RuntimeError):
    """Apple's certificate status could not be checked now; the same payload may verify later."""


@dataclass(frozen=True)
class _SignedNotice:
    """A notification and the two payloads signed inside it, all verified."""

    notice: ResponseBodyV2DecodedPayload
    transaction: JWSTransactionDecodedPayload | None
    renewal: JWSRenewalInfoDecodedPayload | None


def _root_certificates() -> list[bytes]:
    return [_ROOT_CERTIFICATE.read_bytes()]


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


def _accepted_verifiers() -> list[SignedDataVerifier]:
    """Return a verifier for each environment and app this deployment takes Apple's word about."""
    if settings.APPLE_APP_ID is None:
        raise AppleSignatureError("Apple purchases are not set up on this deployment")
    environments = [Environment.PRODUCTION, Environment.SANDBOX]
    bundles = [APPLE_BUNDLE_ID]
    if settings.deployment.dev_tools:
        # The library does not check an Xcode payload's signature: anyone can write one. It goes
        # first because every other verifier takes the missing signature for a forged one.
        environments.insert(0, Environment.XCODE)
        bundles.append(APPLE_DEV_BUNDLE_ID)
    return [_verifier(environment, bundle) for environment in environments for bundle in bundles]


def _verified(read: Callable[[SignedDataVerifier], _T]) -> _T:
    """Return what read makes of a payload with the one verifier it is meant for."""
    for verifier in _accepted_verifiers():
        try:
            return read(verifier)
        except VerificationException as error:
            if error.status in _MEANT_FOR_ANOTHER:
                continue
            if error.status is VerificationStatus.RETRYABLE_VERIFICATION_FAILURE:
                raise AppleVerificationUnavailable(
                    "Apple's certificate check did not answer"
                ) from error
            raise AppleSignatureError(f"verification failed: {error.status.name}") from error
    raise AppleSignatureError("signed for an app or environment this deployment refuses")


def _present(value: _T | None, name: str) -> _T:
    if value is None:
        raise ApplePayloadUnreadable(f"Apple's payload has no {name}")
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
        quantity=transaction.quantity or 1,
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
    cannot be told yet, and ApplePayloadUnreadable when it lacks a field GAIA needs.
    """
    transaction = _verified(
        lambda verifier: verifier.verify_and_decode_transaction(signed_transaction)
    )
    return _purchase(transaction, _status_by_clock(transaction, now))


def _decoded_notice(verifier: SignedDataVerifier, signed_payload: str) -> _SignedNotice:
    """Verify a notification and, with the same verifier, what is signed inside it."""
    notice = verifier.verify_and_decode_notification(signed_payload)
    data = notice.data
    return _SignedNotice(
        notice=notice,
        transaction=verifier.verify_and_decode_transaction(data.signedTransactionInfo)
        if data and data.signedTransactionInfo
        else None,
        renewal=verifier.verify_and_decode_renewal_info(data.signedRenewalInfo)
        if data and data.signedRenewalInfo
        else None,
    )


def read_notification(signed_payload: str) -> AppleNotification:
    """Verify an App Store server notification and the purchase and renewal signed inside it.

    Raises as read_purchase does. The status is Apple's own, not the notification's name.
    """
    signed = _verified(lambda verifier: _decoded_notice(verifier, signed_payload))
    notice, transaction, renewal = signed.notice, signed.transaction, signed.renewal

    name = _present(notice.rawNotificationType, "notificationType")
    status = notice.data.status if notice.data else None
    return AppleNotification(
        notification_id=_present(notice.notificationUUID, "notificationUUID"),
        event_type=f"{name}.{notice.rawSubtype}" if notice.rawSubtype else name,
        kind=AppleNoticeKind(name) if name in set(AppleNoticeKind) else AppleNoticeKind.OTHER,
        purchase=_purchase(transaction, _STATUS[status]) if transaction and status else None,
        renewal=_renewal(renewal, status) if renewal and status else None,
    )
