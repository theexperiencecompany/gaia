"""Events about the email GAIA sends its users."""

from typing import ClassVar, Literal

from shared.py.analytics.catalog.base import ServerEvent, WebEvent
from shared.py.analytics.catalog.properties import Identifier

__all__ = ["PlatformEmailKind", "PlatformEmailSent", "PlatformEmailVisited"]

#: EmailKind's values; kept equal by a test in apps/api.
PlatformEmailKind = Literal[
    "welcome",
    "getting_started",
    "win_back",
    "badge",
    "brief",
    "notification",
    "billing",
    "support",
    "account",
    "news",
]


class PlatformEmailSent(ServerEvent):
    """The email provider took an email to a user."""

    event: ClassVar[str] = "platform_email:sent"
    previous_names: ClassVar[tuple[str, ...]] = ("nurture:email_sent",)
    budget_per_user_day: ClassVar[int] = 50

    kind: PlatformEmailKind
    #: Which one of its kind: a getting-started step's key.
    step: Identifier | None = None


class PlatformEmailVisited(WebEvent):
    """Someone reached the web app through a link in an email, signing in on the way or not; once per tab."""

    event: ClassVar[str] = "platform_email:visited"
    budget_per_user_day: ClassVar[int] = 50

    kind: PlatformEmailKind
    step: Identifier | None = None
