"""Domain senders for every platform email GAIA delivers."""

from datetime import datetime

from app.config.settings import settings
from app.constants.apple_purchases import APPLE_SUBSCRIPTIONS_URL
from app.constants.email import (
    ACCOUNT_DELETION_EMAIL_IDEMPOTENCY_KEY_TEMPLATE,
    CONTACT_EMAIL,
    DISCORD_URL,
    FOUNDER_MEETING_URL,
    FOUNDER_SENDER,
    SUPPORT_EMAIL_IDEMPOTENCY_KEY_TEMPLATE,
    SUPPORT_SENDER,
    TWITTER_URL,
    WELCOME_EMAIL_IDEMPOTENCY_KEY_TEMPLATE,
    WHATSAPP_URL,
    EmailKind,
    EmailTopic,
)
from app.constants.log_tags import LogTag
from app.constants.notifications import SUBSCRIPTION_SETTINGS_PATH
from app.models.email_models import EmailMessage
from app.models.outbox_models import AccountDeletionEmail
from app.models.support_models import SupportEmailNotification, SupportRequestType
from app.schemas.account_deletion import DeletionEnds
from app.services.email.providers import get_marketing_contacts
from app.services.email.service import render_email_template, send_email
from app.services.notification.unsubscribe import build_unsubscribe_url
from shared.py.wide_events import log


def _support_request_type_label(request_type: SupportRequestType) -> str:
    return "Support Request" if request_type == SupportRequestType.SUPPORT else "Feature Request"


async def send_support_team_notification(
    notification_data: SupportEmailNotification, support_email: str
) -> None:
    """Email one support address that a new support/feature request was created."""
    log.set(
        ticket_id=notification_data.ticket_id,
        request_type=notification_data.type.value,
        user_email=notification_data.user_email,
    )
    subject = f"[{notification_data.ticket_id}] New {notification_data.type.value.title()} Request: {notification_data.title}"
    html_content = render_email_template(
        "support_to_admin.html",
        request_type_label=_support_request_type_label(notification_data.type),
        ticket_id=notification_data.ticket_id,
        title=notification_data.title,
        description=notification_data.description,
        user_name=notification_data.user_name,
        user_email=notification_data.user_email,
        admin_url=f"{settings.FRONTEND_URL}/admin/support/{notification_data.ticket_id}",
        attachments=notification_data.attachments,
    )
    await send_email(
        EmailMessage(
            sender=SUPPORT_SENDER,
            to=[support_email],
            subject=subject,
            html=html_content,
            reply_to=notification_data.user_email,
            idempotency_key=SUPPORT_EMAIL_IDEMPOTENCY_KEY_TEMPLATE.format(
                ticket_id=notification_data.ticket_id, recipient=support_email
            ),
        ),
        kind=EmailKind.SUPPORT,
        user_id=None,
    )
    log.info(f"{LogTag.MAIL} Support notification sent to", support_email=support_email)


async def send_support_to_user_email(
    notification_data: SupportEmailNotification, *, user_id: str | None
) -> None:
    """Confirm to the requester that their request arrived; user_id is None for a visitor."""
    subject = f"[{notification_data.ticket_id}] Your {notification_data.type.value} request has been received"
    html_content = render_email_template(
        "support_to_user.html",
        request_type_label=_support_request_type_label(notification_data.type),
        user_name=notification_data.user_name,
        ticket_id=notification_data.ticket_id,
        title=notification_data.title,
        description=notification_data.description,
        expected_response_time="24 hours",
    )
    await send_email(
        EmailMessage(
            sender=SUPPORT_SENDER,
            to=[notification_data.user_email],
            subject=subject,
            html=html_content,
            idempotency_key=SUPPORT_EMAIL_IDEMPOTENCY_KEY_TEMPLATE.format(
                ticket_id=notification_data.ticket_id, recipient="user"
            ),
        ),
        kind=EmailKind.SUPPORT,
        user_id=user_id,
    )
    log.info(
        f"{LogTag.MAIL} Confirmation email sent to user",
        user_email=notification_data.user_email,
    )


async def send_pro_subscription_email(
    user_name: str, user_email: str, *, user_id: str, idempotency_key: str
) -> None:
    """Send welcome email to user who upgraded to Pro subscription; a repeat under idempotency_key is dropped."""
    try:
        html_content = render_email_template(
            "subscribed.html",
            user_name=user_name,
            discord_url=DISCORD_URL,
            whatsapp_url=WHATSAPP_URL,
            twitter_url=TWITTER_URL,
        )

        await send_email(
            EmailMessage(
                sender=FOUNDER_SENDER,
                to=[user_email],
                subject="Welcome to GAIA Pro! 🚀",
                html=html_content,
                reply_to=CONTACT_EMAIL,
                idempotency_key=idempotency_key,
            ),
            kind=EmailKind.BILLING,
            user_id=user_id,
        )
        log.info(f"{LogTag.MAIL} Pro subscription welcome email sent to", user={"id": user_id})
    except Exception as e:
        log.error(
            f"{LogTag.MAIL} Failed to send pro subscription email to",
            user={"id": user_id},
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def send_apple_ended_email(
    *, user_name: str | None, user_email: str, user_id: str, price: str, idempotency_key: str
) -> None:
    """Tell someone their Pro through Apple ended, and what it costs on the web."""
    await send_email(
        EmailMessage(
            sender=FOUNDER_SENDER,
            to=[user_email],
            subject="Your GAIA Pro through Apple has ended",
            html=render_email_template(
                "apple_ended.html",
                user_name=user_name,
                price=price,
                pricing_url=f"{settings.FRONTEND_URL}/pricing",
                contact_email=CONTACT_EMAIL,
            ),
            reply_to=CONTACT_EMAIL,
            idempotency_key=idempotency_key,
        ),
        kind=EmailKind.BILLING,
        user_id=user_id,
    )


async def send_paying_twice_email(
    *, user_name: str | None, user_email: str, user_id: str, idempotency_key: str
) -> None:
    """Tell someone they pay both Apple and the web for Pro, and how to end either."""
    await send_email(
        EmailMessage(
            sender=FOUNDER_SENDER,
            to=[user_email],
            subject="You're paying for GAIA twice",
            html=render_email_template(
                "paying_twice.html",
                user_name=user_name,
                plan_url=f"{settings.FRONTEND_URL}{SUBSCRIPTION_SETTINGS_PATH}",
                apple_url=APPLE_SUBSCRIPTIONS_URL,
                contact_email=CONTACT_EMAIL,
            ),
            reply_to=CONTACT_EMAIL,
            idempotency_key=idempotency_key,
        ),
        kind=EmailKind.BILLING,
        user_id=user_id,
    )


async def send_welcome_email(
    user_email: str, user_name: str | None = None, *, user_id: str
) -> None:
    """Send welcome email to a new user."""
    try:
        html_content = render_email_template(
            "welcome.html",
            user_name=user_name,
            contact_email=CONTACT_EMAIL,
            discord_url=DISCORD_URL,
            whatsapp_url=WHATSAPP_URL,
            twitter_url=TWITTER_URL,
            founder_meeting_url=FOUNDER_MEETING_URL,
            cta_url=f"{settings.FRONTEND_URL}/login",
            cta_label="Get Started",
        )

        await send_email(
            EmailMessage(
                sender=FOUNDER_SENDER,
                to=[user_email],
                subject="From the founder of GAIA, personally",
                html=html_content,
                reply_to=CONTACT_EMAIL,
                idempotency_key=WELCOME_EMAIL_IDEMPOTENCY_KEY_TEMPLATE.format(user_id=user_id),
            ),
            kind=EmailKind.WELCOME,
            user_id=user_id,
        )
        log.info(f"{LogTag.MAIL} Welcome email sent to", user={"id": user_id})
    except Exception as e:
        log.error(
            f"{LogTag.MAIL} Failed to send welcome email to",
            user={"id": user_id},
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def add_marketing_contact(
    user_email: str, user_name: str | None = None, *, user_id: str
) -> None:
    """Add a new user to the marketing audience, if the deployment keeps one.

    Records the failure and re-raises, like every other sender here. Swallowing
    it made the caller's own except branch unreachable, so the worker job logged
    a contact as added and stamped it settled while the provider had rejected
    it — the user never entered the nurture sequence and nothing said so.
    """
    try:
        contacts = get_marketing_contacts()
        if contacts is None:
            log.info(f"{LogTag.MAIL} No marketing audience; skipping contact", user={"id": user_id})
            return
        await contacts.add_contact(user_email, user_name)
        log.info(f"{LogTag.MAIL} Contact added to marketing audience", user={"id": user_id})
    except Exception as e:
        log.error(
            f"{LogTag.MAIL} Failed to add marketing contact for",
            user={"id": user_id},
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def remove_marketing_contact(user_email: str) -> None:
    """Remove an erased user from the marketing audience, if the deployment keeps one; raises when they stay."""
    contacts = get_marketing_contacts()
    if contacts is not None:
        await contacts.remove_contact(user_email)


def _long_date(moment: datetime) -> str:
    return f"{moment:%B} {moment.day}, {moment.year}"


async def send_account_deletion_email(
    *,
    user_name: str | None,
    user_email: str,
    user_id: str,
    requested_at: datetime,
    erase_after: datetime,
    ends: DeletionEnds,
) -> None:
    """Tell someone, once per request, when the account they deleted is erased and how to get it back until then."""
    await send_email(
        EmailMessage(
            sender=SUPPORT_SENDER,
            to=[user_email],
            subject="Your GAIA account will be deleted",
            html=render_email_template(
                "account_deletion.html",
                user_name=user_name,
                ends=ends,
                erase_on=_long_date(erase_after),
                pro_until=_long_date(ends.pro_until) if ends.pro_until else None,
                cta_url=f"{settings.FRONTEND_URL}/login",
                cta_label="Sign in to restore it",
            ),
            reply_to=CONTACT_EMAIL,
            idempotency_key=ACCOUNT_DELETION_EMAIL_IDEMPOTENCY_KEY_TEMPLATE.format(
                user_id=user_id, requested_at=requested_at.isoformat()
            ),
        ),
        kind=EmailKind.ACCOUNT,
        user_id=user_id,
        owed_as=lambda message: AccountDeletionEmail(
            user_id=user_id, requested_at=requested_at, message=message
        ),
    )


async def send_inactive_user_email(
    user_email: str, user_id: str, user_name: str | None = None
) -> None:
    """Send the re-engagement email to an inactive user.

    Send/skip throttling is the caller's policy (see workers/tasks/user_tasks.py).
    """
    try:
        html_content = render_email_template(
            "inactive.html",
            user_name=user_name,
            contact_email=CONTACT_EMAIL,
            cta_url=f"{settings.FRONTEND_URL}/login",
            cta_label="Log In",
            unsubscribe_url=build_unsubscribe_url(user_id, EmailTopic.TIPS),
        )

        await send_email(
            EmailMessage(
                sender=FOUNDER_SENDER,
                to=[user_email],
                subject="We miss you at GAIA 🌱",
                html=html_content,
                reply_to=CONTACT_EMAIL,
            ),
            kind=EmailKind.WIN_BACK,
            user_id=user_id,
        )
        log.info(f"{LogTag.MAIL} Inactive user email sent to", user={"id": user_id})
    except Exception as e:
        log.error(
            f"{LogTag.MAIL} Failed to send inactive user email to",
            user={"id": user_id},
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def send_badge_earned_email(
    user_email: str,
    user_name: str | None,
    user_id: str,
    tier: str,
    top_label: str,
) -> bool:
    """Congratulate a user the first time they reach a badge tier; False when they turned tips off.

    Send-once semantics live with the caller (sync_activity_tiers promotes
    monotonically), so this stays a dumb sender like the rest of this module.
    """
    html_content = render_email_template(
        "badge_earned.html",
        user_name=user_name,
        tier_name=tier.capitalize(),
        top_label=top_label,
        usage_url=f"{settings.FRONTEND_URL}/settings/usage",
        contact_email=CONTACT_EMAIL,
        unsubscribe_url=build_unsubscribe_url(user_id, EmailTopic.TIPS),
    )

    return await send_email(
        EmailMessage(
            sender=FOUNDER_SENDER,
            to=[user_email],
            subject=f"You're in the top {top_label} of GAIA users",
            html=html_content,
            reply_to=CONTACT_EMAIL,
        ),
        kind=EmailKind.BADGE,
        user_id=user_id,
    )
