"""Response schemas for the connected-apps consent and grant management API."""

from datetime import datetime

from pydantic import Field

from app.models.connected_app import ConnectedAppAccess
from app.schemas.common import ResponseModel


class ConnectedAppIdentity(ResponseModel):
    """How an app is shown: a metadata-document app is verified by the host that serves it."""

    name: str = Field(description="The app's name, else its identity host")
    identity_host: str = Field(
        description="The host vouching for the app: its document's for a verified app, "
        "else the first redirect URI's"
    )
    verified: bool = Field(description="Whether the identity host proved the app is theirs")
    logo_uri: str | None = Field(description="The app's logo, when served over https")
    redirect_host: str = Field(description="Where approving sends the browser")


class ConnectedAppAccessLevel(ResponseModel):
    """What one access level lets an app use."""

    access: ConnectedAppAccess
    allows: list[str] = Field(description="Display names of the GAIA tool categories it reaches")


class ConsentPromptResponse(ResponseModel):
    """What the consent page shows for a pending request."""

    app: ConnectedAppIdentity
    offered: ConnectedAppAccess = Field(description="The most the app asked for")
    current_access: ConnectedAppAccess | None = Field(
        description="The live access this app already holds, which approving replaces"
    )
    requires_upgrade: bool = Field(description="Whether approving needs GAIA Pro first")
    access_levels: list[ConnectedAppAccessLevel] = Field(
        description="What each access level lets the app use, read first"
    )


class ConsentRedirectResponse(ResponseModel):
    """Where to send the browser after a decision: the app's redirect URI with the outcome."""

    redirect_url: str


class ConnectedAppResponse(ResponseModel):
    """One app connected to the user's GAIA."""

    grant_id: str
    app: ConnectedAppIdentity
    access: ConnectedAppAccess
    connected_at: datetime
    last_used_at: datetime | None = Field(
        description="The last token refresh; at most one token lifetime behind the app's use"
    )


class ConnectedAppListResponse(ResponseModel):
    """The apps connected to the user's GAIA, newest first."""

    apps: list[ConnectedAppResponse]
