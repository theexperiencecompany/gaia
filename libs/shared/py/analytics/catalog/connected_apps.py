"""Connected app events: an outside AI app authorized to act on a user's GAIA, or disconnected."""

from typing import ClassVar, Literal

from shared.py.analytics.catalog.base import ServerEvent, WebEvent

__all__ = [
    "ConnectedAppAccessName",
    "ConnectedAppAccessNarrowed",
    "ConnectedAppAuthorized",
    "ConnectedAppConsentDeclined",
    "ConnectedAppRegistrationName",
    "ConnectedAppRevoked",
    "ConnectedAppRevokeReasonName",
    "ConnectedAppServerUrlCopied",
]

#: How the app introduced itself: dynamic client registration, or a client metadata document.
ConnectedAppRegistrationName = Literal["dcr", "cimd"]
ConnectedAppAccessName = Literal["read", "read_write"]
ConnectedAppRevokeReasonName = Literal["user", "refresh_reuse", "idle", "member_removed", "client"]


class ConnectedAppAuthorized(ServerEvent):
    """A user approved a connected app; reauthorized when the app already held a grant."""

    event: ClassVar[str] = "connected_app:authorized"
    budget_per_user_day: ClassVar[int] = 50

    registration: ConnectedAppRegistrationName
    access: ConnectedAppAccessName
    reauthorized: bool


class ConnectedAppRevoked(ServerEvent):
    """A connected app's grant ended, by the user or on its own."""

    event: ClassVar[str] = "connected_app:revoked"
    budget_per_user_day: ClassVar[int] = 50

    reason: ConnectedAppRevokeReasonName


class ConnectedAppAccessNarrowed(ServerEvent):
    """A user made a connected app read-only from Settings."""

    event: ClassVar[str] = "connected_app:access_narrowed"
    budget_per_user_day: ClassVar[int] = 50

    registration: ConnectedAppRegistrationName


class ConnectedAppConsentDeclined(ServerEvent):
    """A user refused an app on the consent page."""

    event: ClassVar[str] = "connected_app:consent_declined"
    budget_per_user_day: ClassVar[int] = 50

    registration: ConnectedAppRegistrationName


class ConnectedAppServerUrlCopied(WebEvent):
    """A user copied GAIA's MCP server URL from Settings: the funnel's first step, which the server never sees."""

    event: ClassVar[str] = "connected_app:server_url_copied"
    budget_per_user_day: ClassVar[int] = 50
