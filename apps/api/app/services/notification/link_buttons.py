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

_OUTSIDE_THE_APP = frozenset({LinkPurpose.LIVE_BROWSER, LinkPurpose.WATCHED_PAGE})


def link_button(link: TellLink) -> NotificationAction:
    """Return the link as a button under the message; the live browser and a watched page open outside the app."""
    return NotificationAction(
        type=ActionType.REDIRECT,
        label=LINK_BUTTON_LABELS[link.purpose].format(name=link.name),
        style=ActionStyle.PRIMARY,
        config=ActionConfig(
            redirect=RedirectConfig(
                url=link.url,
                open_in_new_tab=link.purpose in _OUTSIDE_THE_APP,
                close_notification=True,
            )
        ),
    )
