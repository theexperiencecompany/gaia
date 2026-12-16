"""A link a message carries, as the notification button every surface attaches under it."""

from app.constants.notifications import LINK_BUTTON_LABELS, LinkPurpose
from app.models.notification.notification_models import (
    ActionConfig,
    ActionStyle,
    ActionType,
    NotificationAction,
    RedirectConfig,
)
from app.models.tell_models import TellLink


def link_button(link: TellLink) -> NotificationAction:
    """Return the link as a button under the message; the live browser opens outside the app."""
    return NotificationAction(
        type=ActionType.REDIRECT,
        label=LINK_BUTTON_LABELS[link.purpose].format(name=link.name),
        style=ActionStyle.PRIMARY,
        config=ActionConfig(
            redirect=RedirectConfig(
                url=link.url,
                open_in_new_tab=link.purpose is LinkPurpose.LIVE_BROWSER,
                close_notification=True,
            )
        ),
    )
