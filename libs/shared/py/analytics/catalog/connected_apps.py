"""Connected app events: an outside AI app that lost its access to a user's GAIA."""

from typing import ClassVar, Literal

from shared.py.analytics.catalog.base import ServerEvent

__all__ = [
    "ConnectedAppRevoked",
    "ConnectedAppRevokeReasonName",
]

ConnectedAppRevokeReasonName = Literal["user", "refresh_reuse", "idle", "member_removed", "client"]


class ConnectedAppRevoked(ServerEvent):
    """A connected app's grant ended, by the user or on its own."""

    event: ClassVar[str] = "connected_app:revoked"
    budget_per_user_day: ClassVar[int] = 50

    reason: ConnectedAppRevokeReasonName
