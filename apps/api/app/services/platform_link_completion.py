"""The shared tail of every successful platform link.

Two routes create a link and each owes the same follow-through — the "you're
connected" greeting, the account-FS sync, the analytics event, the audit trail
on a rejected attempt:

- POST /platform-links/{platform} — the bot mints a token, the web redeems it.
- POST /bot/redeem-link-code — the web mints a code, the bot redeems it on a yes.

They live in different routers, so without one implementation they drift. It
lives here rather than in platform_link_service because
outbound_delivery already imports that module.
"""

from collections.abc import Mapping

from app.constants.outbound import OUTBOUND_TTL_SECONDS_GREETING
from app.models.chat_models import ConversationSource
from app.models.platform_models import PlatformLinkCompletion
from app.services.account_fs import schedule_account_sync
from app.services.analytics_service import capture
from app.services.onboarding.onboarding_service import complete_onboarding_on_platform_link
from app.services.outbound_delivery import (
    OutboundResult,
    notify_account_linked,
    publish_outbound_message,
)
from app.services.platform_link_service import (
    AccountHasDifferentPlatformError,
    PlatformAccountTakenError,
    PlatformLinkService,
    link_conflict_error,
)
from app.utils.log_identifiers import hash_platform_user_id
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected
from shared.py.wide_events import log


class PostLinkSideEffectError(Exception):
    """Raised when the follow-through failed but the account link is written.

    The distinction is what a caller holding a single-use credential (a one-tap
    link code, a link token) acts on: a refusal leaves the credential good for
    the retry it asks for, while this one must spend it. Redeemed a second time
    it would find the link already there and publish the first contact again.
    """


async def complete_platform_link(
    user_id: str,
    platform: str,
    platform_user_id: str,
    profile: Mapping[str, str | None] | None = None,
    *,
    first_contact: list[str] | None = None,
) -> PlatformLinkCompletion:
    """Link the account and run every side effect a successful link owes.

    first_contact, when given, is delivered as-is on the outbound queue; the
    result reports whether it went out, since nothing retries the publish.
    Raises AppError(409) when the platform account belongs to another user, and
    PostLinkSideEffectError for any failure after the link is already written.
    """
    try:
        result = await PlatformLinkService.link_account(
            user_id, platform, platform_user_id, profile=profile
        )
    except (PlatformAccountTakenError, AccountHasDifferentPlatformError) as e:
        # No raw identifiers beyond the resource being linked: the actor,
        # provider and reason are what make a rejected attempt findable.
        log.audit(
            "platform account link rejected",
            actor=user_id,
            resource=hash_platform_user_id(platform_user_id),
            provider=platform,
            error_type=type(e).__name__,
            error=str(e),
        )
        # A bare ValueError (empty platform_user_id, a missing user) is deliberately
        # NOT caught here: it's an internal fault, not a 409.
        raise link_conflict_error(e) from e

    # Everything below runs against a link that is already written: a failure is
    # re-raised, nothing swallowed, but named so a caller holding a single-use
    # credential spends it instead of handing it back for a duplicate retry.
    try:
        delivered = True
        if first_contact:
            delivery = await publish_outbound_message(
                ConversationSource(platform),
                user_id,
                first_contact,
                ttl_seconds=OUTBOUND_TTL_SECONDS_GREETING,
            )
            delivered = delivery is OutboundResult.PUBLISHED
            if not delivered:
                # The link itself held; the one message a new user is guaranteed
                # to read did not. Loud, because nothing else will retry it — and
                # reported back so the caller can have the bot send it instead.
                log.warning(
                    "first contact was not delivered after a one-tap link",
                    platform=platform,
                    user_id=user_id,
                    outcome=delivery.value,
                )
        elif result.is_new_link:
            await notify_account_linked(platform, user_id)
        schedule_account_sync(user_id)
        if result.is_new_link:
            await complete_onboarding_on_platform_link(user_id)
            # Only a link that did not exist a moment ago is a connection, so an
            # idempotent re-link never captures.
            capture(
                UserId(user_id),
                IntegrationConnected(integration_id=platform, is_new_link=result.is_new_link),
            )
    except Exception as e:
        raise PostLinkSideEffectError(
            f"the {platform} link was written but its follow-through failed: {e}"
        ) from e
    return PlatformLinkCompletion(link=result, first_contact_delivered=delivered)
