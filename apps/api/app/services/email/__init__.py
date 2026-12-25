"""Platform transactional email — see README.md for how to add or swap providers."""

from app.models.email_models import EmailMessage
from app.services.email.senders import (
    add_marketing_contact,
    remove_marketing_contact,
    send_account_deletion_email,
    send_apple_ended_email,
    send_badge_earned_email,
    send_inactive_user_email,
    send_paying_twice_email,
    send_pro_subscription_email,
    send_support_team_notification,
    send_support_to_user_email,
    send_welcome_email,
)
from app.services.email.service import (
    can_email_users,
    forget_recipient,
    render_email_template,
    send_email,
)

__all__ = [
    "EmailMessage",
    "add_marketing_contact",
    "can_email_users",
    "forget_recipient",
    "remove_marketing_contact",
    "render_email_template",
    "send_account_deletion_email",
    "send_badge_earned_email",
    "send_email",
    "send_inactive_user_email",
    "send_apple_ended_email",
    "send_paying_twice_email",
    "send_pro_subscription_email",
    "send_support_team_notification",
    "send_support_to_user_email",
    "send_welcome_email",
]
