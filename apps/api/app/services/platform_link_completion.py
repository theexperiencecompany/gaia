"""The shared tail of every successful platform link.

Two routes create a link and each owes the same follow-through — the "you're
connected" greeting, the account-FS sync, the analytics event, the audit trail
on a rejected attempt:

- POST /platform-links/{platform} — the bot mints a token, the web redeems it.
- POST /bot/redeem-link-code — the web mints a code, the bot redeems it on a yes.

They live in different routers, so without one implementation they drift.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import uuid4

from app.agents.core.background.platform_chat import ProactiveMessage, post_to_platform_chat
from app.constants.notifications import ProactiveMessageClass
from app.models.chat_models import BOT_CONVERSATION_SOURCES, ConversationSource
from app.models.conversation_log_models import UserMessage
from app.models.platform_models import PlatformLinkResult
from app.models.user_models import AuthenticatedUser
from app.services.account_fs import schedule_account_sync
from app.services.analytics_service import capture
from app.services.bot_service import BotService
from app.services.conversation.log import accept
from app.services.conversation.runtime import runtime_ports
from app.services.delivery.chat_channel import ChatChannel
from app.services.onboarding.onboarding_service import complete_onboarding_on_platform_link
from app.services.platform_link_service import (
    AccountHasDifferentPlatformError,
    PlatformAccountTakenError,
    PlatformLinkService,
    link_conflict_error,
)
from app.utils.log_identifiers import hash_platform_user_id
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER
from shared.py.wide_events import log

#: The origin of the greeting, logged at account linking.
FIRST_CONTACT_ORIGIN = "first_contact"


class PostLinkSideEffectError(Exception):
    """Raised when the follow-through failed but the account link is written.

    The distinction is what a caller holding a single-use credential (a one-tap
    link code, a link token) acts on: a refusal leaves the credential good for
    the retry it asks for, while this one must spend it. Redeemed a second time
    it would find the link already there and publish the first contact again.
    """


@dataclass(frozen=True, slots=True)
class FirstContact:
    """GAIA's introduction after a one-tap link: its bubbles, and what the user sent with the code, if anything."""

    bubbles: list[str]
    user_message: str | None = None


def account_linked_text(source: ConversationSource) -> str:
    """GAIA's "you're connected" on a chat app, as CommonMark each bot renders its own way."""
    return (
        "✅ **You're connected**\n\n"
        f"Your {source.display_name} account is linked. "
        "Message me anytime, or send `/help` to see what I can do."
    )


async def _greet(user_id: str, channel: ChatChannel, contact: FirstContact) -> None:
    """Log the greeting in the user's chat, after what they sent; the platform's bot delivers it."""
    user = AuthenticatedUser(user_id=user_id)
    link_id = uuid4().hex
    if contact.user_message:
        conversation_id = await BotService.get_or_create_session(
            channel.source.value, channel.platform_user_id, None, user, is_dm=True
        )
        said = UserMessage(
            id=f"first-contact:{link_id}:user",
            text=contact.user_message,
            surface=channel.source,
            first_contact=True,
        )
        await accept(runtime_ports(), conversation_id, user_id, said)
    await post_to_platform_chat(
        user=user,
        channel=channel,
        message=ProactiveMessage(
            notice_id=f"first-contact:{link_id}:intro",
            text=NEW_MESSAGE_BREAKER.join(contact.bubbles),
            origin=FIRST_CONTACT_ORIGIN,
            message_class=ProactiveMessageClass.USER_TRIGGERED,
        ),
    )


async def complete_platform_link(
    user_id: str,
    platform: str,
    platform_user_id: str,
    profile: Mapping[str, str | None] | None = None,
    *,
    first_contact: FirstContact | None = None,
) -> PlatformLinkResult:
    """Link the account and run every side effect a successful link owes.

    A new link is greeted with first_contact, or with the generic text when there is none;
    a first contact is said even when the link already existed, since it answers a tap.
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
        source = ConversationSource.coerce(platform)
        if (
            source is not None
            and source in BOT_CONVERSATION_SOURCES
            and (first_contact or result.is_new_link)
        ):
            await _greet(
                user_id,
                ChatChannel(source=source, platform_user_id=platform_user_id),
                first_contact or FirstContact([account_linked_text(source)]),
            )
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
    return result
