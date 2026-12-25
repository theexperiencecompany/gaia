"""Notification events."""

from typing import ClassVar, Literal

from shared.py.analytics.catalog.base import ServerEvent, WebEvent
from shared.py.analytics.catalog.delivery import ProactiveDestinationBasis, ProactiveDestinationKind
from shared.py.analytics.catalog.properties import Identifier

__all__ = [
    "NotificationAgentSent",
    "NotificationActionExecuted",
    "NotificationBulkAction",
    "NotificationPushDisabled",
    "NotificationPushEnabled",
    "NotificationRead",
    "NotificationUnsubscribed",
    "NotificationViewed",
    "UnsubscribedTopic",
]

#: What an unsubscribe link stopped: EmailTopic's values, or all of it; kept equal by a test in apps/api.
UnsubscribedTopic = Literal["briefs", "updates", "tips", "news", "all"]


class NotificationRead(ServerEvent):
    """A user marked a notification read."""

    event: ClassVar[str] = "notification:read"
    previous_names: ClassVar[tuple[str, ...]] = ("notification:dismissed",)
    budget_per_user_day: ClassVar[int] = 10

    count: int


class NotificationBulkAction(ServerEvent):
    """A user applied one action to several notifications at once."""

    event: ClassVar[str] = "notification:bulk_action"
    budget_per_user_day: ClassVar[int] = 50

    action: Identifier
    successful: int
    total: int


class NotificationActionExecuted(ServerEvent):
    """A user ran an action button on a notification."""

    event: ClassVar[str] = "notification:action_executed"
    budget_per_user_day: ClassVar[int] = 50


class NotificationUnsubscribed(ServerEvent):
    """A user stopped some or all of GAIA's email from an unsubscribe link."""

    event: ClassVar[str] = "notification:unsubscribed"
    budget_per_user_day: ClassVar[int] = 10

    topic: UnsubscribedTopic


class NotificationAgentSent(ServerEvent):
    """The agent's send_notification sent one, or folded it into the reply already reaching the user.

    destination is set only when the agent named no channel and GAIA chose where it goes.
    """

    event: ClassVar[str] = "notification:agent_sent"
    budget_per_user_day: ClassVar[int] = 50

    outcome: Literal["sent", "folded_into_reply"]
    destination: ProactiveDestinationKind | None = None
    destination_basis: ProactiveDestinationBasis | None = None


class NotificationPushEnabled(ServerEvent):
    """A user turned GAIA's notifications on for a phone that had none of theirs."""

    event: ClassVar[str] = "notification:push_enabled"
    budget_per_user_day: ClassVar[int] = 10

    platform: Literal["ios", "android"]


class NotificationPushDisabled(ServerEvent):
    """A user turned GAIA's notifications off for one phone, in the app or in the phone's own settings."""

    event: ClassVar[str] = "notification:push_disabled"
    budget_per_user_day: ClassVar[int] = 10


class NotificationViewed(WebEvent):
    """A user clicked a notification in the notification center popover."""

    event: ClassVar[str] = "notification:viewed"
    budget_per_user_day: ClassVar[int] = 10

    notification_id: Identifier
    source: Literal["popover"]
