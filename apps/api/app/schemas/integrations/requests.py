"""
Integration request models.

These models define the expected input for integration API endpoints.
Re-exported from the original location for backwards compatibility.
"""

from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from app.constants.auth import MOBILE_CONNECT_RETURN_PATH
from app.constants.connectors import MAX_CREDENTIAL_FIELDS, MCP_TOKEN_FIELD
from app.helpers.mcp_helpers import dialable_mcp_server_url


class AddUserIntegrationRequest(BaseModel):
    """Request to add an integration to user's workspace."""

    integration_id: str = Field(..., description="ID of integration to add")


class CreateCustomIntegrationRequest(BaseModel):
    """Request to create a custom MCP integration."""

    name: str = Field(..., min_length=1, max_length=100)
    description: str | None = Field(None, min_length=1, max_length=500)
    category: str = Field(default="custom")
    server_url: str = Field(..., description="MCP server URL")
    requires_auth: bool = Field(False)
    auth_type: Literal["none", "oauth", "bearer"] | None = Field(None)
    is_public: bool = Field(False)
    bearer_token: str | None = Field(None)

    @field_validator("server_url")
    @classmethod
    def validate_server_url(cls, v: str) -> str:
        """Store the URL as it will be dialed, refusing ones the deployment may not reach.

        Cheap shape check only — the DNS-resolving guard runs on the async
        probe/connect path so request parsing never blocks on a DNS lookup.
        """
        return dialable_mcp_server_url(v)

    @model_validator(mode="after")
    def validate_auth_type(self) -> Self:
        """Require an explicit ``auth_type`` whenever ``requires_auth`` is set."""
        if self.requires_auth and not self.auth_type:
            raise ValueError("auth_type must be specified when requires_auth is True")
        return self


class UpdateCustomIntegrationRequest(BaseModel):
    """Request to update a custom integration (partial update)."""

    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, min_length=1, max_length=500)
    server_url: str | None = None
    requires_auth: bool | None = None
    auth_type: Literal["none", "oauth", "bearer"] | None = None

    @field_validator("server_url")
    @classmethod
    def validate_server_url(cls, v: str | None) -> str | None:
        """Store the URL as it will be dialed, refusing ones the deployment may not reach.

        Cheap shape check only — the DNS-resolving guard runs on the async
        probe/connect path so request parsing never blocks on a DNS lookup.
        """
        if v is None:
            return v
        return dialable_mcp_server_url(v)


class ConnectIntegrationRequest(BaseModel):
    """Request to connect an integration."""

    redirect_path: str = Field(
        default="/integrations",
        description="Frontend path to redirect after OAuth completes",
    )
    return_to: Literal["web", "phone", "desktop"] = Field(
        "web",
        description=(
            "What the sign-in opens in: this browser, ending at redirect_path; the phone app's sheet, "
            "ending back in the app; or, for the desktop app, the system browser, through GAIA's own "
            "connect link"
        ),
    )
    bearer_token: str | None = Field(None)
    connector_fields: dict[str, str] | None = Field(
        None,
        description="A connector's key method, each field the user entered by its name",
        max_length=MAX_CREDENTIAL_FIELDS,
    )
    account_id: str | None = Field(
        None,
        description="An expired account to sign back in, in place, instead of adding one",
    )

    @property
    def mcp_token(self) -> str | None:
        """An MCP server's bearer token: its key field, else the top-level one older clients send."""
        return (self.connector_fields or {}).get(MCP_TOKEN_FIELD) or self.bearer_token

    @property
    def return_path(self) -> str:
        """The path the OAuth state carries to the callback."""
        return MOBILE_CONNECT_RETURN_PATH if self.return_to == "phone" else self.redirect_path


class ConnectHandbackRequest(BaseModel):
    """The one-time code a finished sign-in handed the phone app."""

    code: str = Field(min_length=1)


class ConnectLinkPreviewRequest(BaseModel):
    """A connect link's code, to preview without spending it."""

    code: str = Field(min_length=1)
