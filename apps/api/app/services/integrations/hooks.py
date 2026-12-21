"""What a feature declares to follow a user's integrations as they connect and disconnect."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.models.integration_models import IntegrationAccount


@dataclass(frozen=True, slots=True)
class IntegrationConnection:
    """One connect of a user's integration, as the connect paths report it to their hooks."""

    user_id: str
    integration_id: str
    #: The account that signed in; None for an integration that keeps no accounts (an MCP server).
    account: IntegrationAccount | None
    #: Whether it was not connected a moment ago: False for a re-auth of a live connection, and
    #: for an MCP client reconnecting to a server that never went away.
    newly_connected: bool
    #: Whether it had been connected before, so this connect brings it back.
    reconnected: bool
    #: Whether the account workflows bind to is live after this connect: always for an
    #: integration with no accounts, and for an account app only when its primary came back.
    primary_live: bool


#: Called with the connect.
ConnectHook = Callable[[IntegrationConnection], Awaitable[None]]
#: Called with the user id and the integration id.
DisconnectHook = Callable[[str, str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class IntegrationHooks:
    """One subscriber's hooks; a connect hook is best-effort, a disconnect hook's failure fails the disconnect."""

    name: str
    on_connected: ConnectHook
    on_disconnected: DisconnectHook | None = None
