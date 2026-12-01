"""Vault requests and responses: values go in, and no response ever carries one."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr

from app.constants.vault import (
    VAULT_ITEM_NAME_MAX_CHARS,
    VAULT_MAX_HOSTS,
    VAULT_SECRET_MAX_CHARS,
    SecretRequestKind,
    SecretRequestOutcome,
)
from app.models.connector_auth import CredentialField
from app.models.vault_db_models import VaultItemKind
from app.schemas.common import ResponseModel
from app.utils.sites import site_of


def _site(written: str) -> str:
    """Keep a site's host alone, lowercased and without www.; a site naming no host is refused."""
    named = site_of(written.strip())
    if named is None:
        raise ValueError(f"{written!r} names no site")
    return named


Site = Annotated[str, Field(min_length=1, max_length=253), AfterValidator(_site)]
ItemName = Annotated[str, Field(min_length=1, max_length=VAULT_ITEM_NAME_MAX_CHARS)]
Value = Annotated[SecretStr, Field(min_length=1, max_length=VAULT_SECRET_MAX_CHARS)]


class VaultItemValues(BaseModel):
    """The values of an item, as the user typed them; any left out are kept as they were."""

    model_config = ConfigDict(extra="forbid")

    username: Annotated[str, Field(max_length=VAULT_SECRET_MAX_CHARS)] | None = None
    secret: Value | None = None
    totp_seed: Value | None = None


class CreateVaultItemRequest(VaultItemValues):
    name: ItemName
    kind: VaultItemKind
    hosts: list[Site] = Field(default_factory=list, max_length=VAULT_MAX_HOSTS)
    include_subdomains: bool = Field(
        default=False, description="Also type it on its hosts' subdomains; off, on each host alone"
    )
    secret: Value


class UpdateVaultItemRequest(VaultItemValues):
    """Rename an item, change where it may be used, or replace any of its values."""

    name: ItemName | None = None
    hosts: list[Site] | None = Field(default=None, max_length=VAULT_MAX_HOSTS)
    include_subdomains: bool | None = None


class VaultGrantResponse(ResponseModel):
    """A standing consent: the host the user let GAIA type the item on without asking again."""

    id: int
    host: str
    granted_at: datetime


class VaultItemResponse(ResponseModel):
    """An item as every surface shows it: what it is and where it is used, never a value."""

    id: str
    name: str
    kind: VaultItemKind
    hosts: list[str]
    has_username: bool
    has_totp: bool
    include_subdomains: bool
    created_at: datetime
    secret_updated_at: datetime
    last_used_at: datetime | None = None
    grants: list[VaultGrantResponse] = Field(default_factory=list)


class VaultFormField(ResponseModel):
    """One field of a kind's form, whether a new item must fill it, and whether it holds a value."""

    field: CredentialField
    required: bool
    holds_value: bool = Field(description="On an existing item, an empty one keeps what is stored")


class VaultKindSpec(ResponseModel):
    """A kind of item as every form shows it: its name and its fields, in order."""

    kind: VaultItemKind
    label: str
    fields: list[VaultFormField]


class VaultItemsResponse(ResponseModel):
    items: list[VaultItemResponse]
    kinds: list[VaultKindSpec]


class VaultItemTarget(BaseModel):
    """A vault item the agent asked for: what it is, where it is used, and whether it needs a TOTP."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[SecretRequestKind.VAULT_ITEM] = SecretRequestKind.VAULT_ITEM
    item_kind: VaultItemKind
    name: ItemName
    hosts: list[Site] = Field(default_factory=list, max_length=VAULT_MAX_HOSTS)
    with_totp: bool = False
    replaces_item_id: str | None = None


class ConnectorKeyTarget(BaseModel):
    """A key connector's key method: its fields come from the connector's spec."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[SecretRequestKind.CONNECTOR_KEY] = SecretRequestKind.CONNECTOR_KEY
    integration_id: str


class McpTokenTarget(BaseModel):
    """An MCP server's bearer token."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[SecretRequestKind.MCP_TOKEN] = SecretRequestKind.MCP_TOKEN
    integration_id: str


SecretRequestTarget = Annotated[
    VaultItemTarget | ConnectorKeyTarget | McpTokenTarget, Field(discriminator="kind")
]


class SecretRequestPreview(ResponseModel):
    """What a secret request page or card shows: whose, what for, where, and the fields to fill."""

    request_id: str
    kind: SecretRequestKind
    title: str
    purpose: str = Field(description="One line: what GAIA will use it for and where")
    site: str | None = Field(default=None, description="The host whose icon heads the page")
    icon_url: str | None = None
    fields: list[CredentialField]
    new_hosts: list[str] = Field(
        default_factory=list,
        description="Hosts this would add to the saved item; added only if the user confirms them",
    )
    expires_at: datetime


class SubmitSecretRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: dict[str, SecretStr] = Field(max_length=16)
    add_hosts: bool = Field(
        default=False, description="The user confirmed adding every one of the preview's new_hosts"
    )


class SecretRequestSaved(ResponseModel):
    """The outcome of a save: saved, or refused with the copy the page shows for a retry."""

    status: SecretRequestOutcome
    error: str | None = None
    item_id: str | None = None
