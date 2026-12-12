"""Payloads of the events GAIA emits itself about a user's integrations."""

from pydantic import BaseModel


class IntegrationConnectedPayload(BaseModel):
    """An app account that signed in: the integration_connected event a todo can watch."""

    integration_id: str
    integration_name: str
    #: GAIA's id for the account, the key an account-scoped watch matches on; None without accounts.
    gaia_account_id: str | None = None
    #: The account's name as the user sees it.
    gaia_account: str | None = None
    #: Who the account is on the app (an email, a handle): the same person signing in again keeps it.
    account_label: str | None = None
    #: Whether it was connected before, so this connect brings it back.
    reconnected: bool
