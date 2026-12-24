"""Fetch the App Store notifications GAIA never answered and run each as if it had just arrived."""

from collections import Counter
from datetime import datetime

from appstoreserverlibrary.api_client import AsyncAppStoreServerAPIClient
from appstoreserverlibrary.models.Environment import Environment
from appstoreserverlibrary.models.NotificationHistoryRequest import NotificationHistoryRequest

from app.config.settings import settings
from app.constants.apple_purchases import APPLE_BUNDLE_ID, APPLE_MISSED_NOTIFICATION_LOOKBACK
from app.constants.log_tags import LogTag
from app.models.payment_models import Seller
from app.models.webhook_models import WebhookProcessingStatus
from app.services.payments.apple.products import is_sold_through_apple
from app.services.payments.apple.purchases import process_notification
from app.services.payments.apple.signed_data import ApplePayloadUnreadable
from app.services.payments.webhook_metrics import observe_payment_webhook
from shared.py.wide_events import log


def _client() -> AsyncAppStoreServerAPIClient:
    key, key_id, issuer = (
        settings.APPLE_IAP_PRIVATE_KEY,
        settings.APPLE_IAP_KEY_ID,
        settings.APPLE_IAP_ISSUER_ID,
    )
    if not (key and key_id and issuer):
        raise RuntimeError(
            "Pro is sold through Apple but APPLE_IAP_PRIVATE_KEY, APPLE_IAP_KEY_ID or"
            " APPLE_IAP_ISSUER_ID is unset, so missed notifications cannot be fetched"
        )
    return AsyncAppStoreServerAPIClient(
        key.encode(), key_id, issuer, APPLE_BUNDLE_ID, Environment.PRODUCTION
    )


async def _process(signed_payload: str | None) -> WebhookProcessingStatus:
    """Process one missed notification; raise when it did not land."""
    if signed_payload is None:
        raise ApplePayloadUnreadable("Apple listed a missed notification without its payload")
    result = await process_notification(signed_payload)
    observe_payment_webhook(Seller.APPLE, result.status)
    if result.status is WebhookProcessingStatus.FAILED:
        raise RuntimeError(f"{result.event_type}: {result.message}")
    return result.status


async def replay_missed_notifications(now: datetime) -> Counter[WebhookProcessingStatus]:
    """Process every notification Apple could not deliver lately; return how each ended.

    One already processed is ignored by its claim, and one older than what the subscription has
    seen is stale, so replaying the whole window every day is safe. Raises once every one was
    tried when any did not land.
    """
    outcomes: Counter[WebhookProcessingStatus] = Counter()
    if not is_sold_through_apple():
        return outcomes
    window = NotificationHistoryRequest(
        startDate=int((now - APPLE_MISSED_NOTIFICATION_LOOKBACK).timestamp() * 1000),
        endDate=int(now.timestamp() * 1000),
        onlyFailures=True,
    )
    failures: list[Exception] = []
    client = _client()
    try:
        page_token: str | None = None
        while True:
            page = await client.get_notification_history(page_token, window)
            for missed in page.notificationHistory or []:
                try:
                    outcomes[await _process(missed.signedPayload)] += 1
                except Exception as error:  # the others must still land
                    log.error(
                        f"{LogTag.PAYMENT} Missed Apple notification did not land",
                        error=str(error),
                        error_type=type(error).__name__,
                    )
                    failures.append(error)
            if not page.hasMore:
                break
            page_token = page.paginationToken
    finally:
        await client.async_close()
    if outcomes[WebhookProcessingStatus.PROCESSED]:
        log.warning(
            f"{LogTag.PAYMENT} Apple notifications had been missed",
            recovered=outcomes[WebhookProcessingStatus.PROCESSED],
        )
    if failures:
        raise ExceptionGroup(f"{len(failures)} missed Apple notifications did not land", failures)
    return outcomes
