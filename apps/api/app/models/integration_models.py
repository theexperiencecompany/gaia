"""
Integration Models for MCP Marketplace.

This module defines Pydantic models for:
- Integration catalog (platform + custom MCPs)
- User integration connections
- API request/response schemas
"""

from datetime import UTC, datetime
from enum import StrEnum
import secrets
from typing import Literal, NotRequired, Protocol, TypedDict, cast

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator
from pydantic.alias_generators import to_camel

from app.constants.connectors import CONNECTOR_CATEGORY, MANAGED_BY_CONNECTOR, RUN_CONNECTOR_TOOL
from app.constants.integrations import (
    INTEGRATION_ACCOUNT_ID_PREFIX,
    ConnectMode,
    IntegrationStatus,
    ReadIssue,
    ToolsSetup,
)
from app.helpers.slug_helpers import generate_integration_slug
from app.models.connector_cards import (
    ConnectorCardInfo,
)
from app.models.connector_models import (
    ConnectorSpec,
    StoredConnectorSpec,
)
from app.models.document_models import Document, OwnedDocument
from app.models.field_types import Int32, NonBlankStr
from app.models.mcp_config import AuthType, MCPConfig
from app.models.oauth_models import (
    ConnectionAuth,
    IntegrationContent,
    ManagedBy,
    OAuthIntegration,
)

# One account is live or signed out; only a whole integration can be never signed in.
IntegrationAccountStatus = Literal[IntegrationStatus.CONNECTED, IntegrationStatus.EXPIRED]


def new_account_id() -> str:
    """Mint GAIA's own id for a connected account, independent of the provider that holds it."""
    return f"{INTEGRATION_ACCOUNT_ID_PREFIX}{secrets.token_hex(8)}"


class IntegrationAccount(BaseModel):
    """One account the user linked to an integration; id is GAIA's, connected_account_id the provider's."""

    id: str = Field(min_length=1)
    # The provider's handle for the account (a Composio connected account); only provider calls use it.
    connected_account_id: NonBlankStr
    # Who the account is on the provider (email, handle, workspace), from the
    # integration's metadata_config; empty when the provider exposes none.
    identity: dict[str, str] = Field(default_factory=dict)
    label: str
    nickname: str | None = None
    connected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    #: When the provider grant died; None while the account is connected.
    expired_at: datetime | None = None
    expired_reason: str | None = None

    @computed_field
    @property
    def status(self) -> IntegrationAccountStatus:
        """Connected until the grant dies: expired exactly when expired_at is stamped."""
        return IntegrationStatus.CONNECTED if self.expired_at is None else IntegrationStatus.EXPIRED

    @property
    def display_name(self) -> str:
        return self.nickname or self.label


class StoredIntegrationTool(BaseModel):
    """Tool metadata for frontend display (not used by LLM)."""

    name: NonBlankStr
    description: str | None = None


class IntegrationCapability(BaseModel):
    """One connected integration's tools, as offered to follow-up action generation."""

    name: str
    tools: list[StoredIntegrationTool] = Field(default_factory=list)


class UserIntegrationCapabilities(BaseModel):
    """Tool names and per-integration capabilities for a user's follow-up suggestions."""

    tool_names: list[str] = Field(default_factory=list)
    capabilities: dict[str, IntegrationCapability] = Field(default_factory=dict)
    degraded: bool = Field(
        default=False,
        description=(
            "Whether a connected integration was skipped because it could not be "
            "resolved; such a result is never cached"
        ),
    )


class McpToolsRollupEntry(BaseModel):
    """One integration's entry in the global MCP tool roll-up."""

    tools: list[StoredIntegrationTool] = Field(default_factory=list)
    name: str | None = None
    icon_url: str | None = None


class UserToolNamespaces(BaseModel):
    """The tool namespaces a user can search, as resolved from their connected integrations."""

    namespaces: set[str] = Field(default_factory=set)
    degraded: bool = Field(
        default=False,
        description=(
            "Whether a connected integration was skipped because it could not be "
            "resolved; such a result is never cached"
        ),
    )


class PublicIntegrationSearchHit(BaseModel):
    """One semantic-search hit over public integrations (``search_public_integrations``)."""

    model_config = ConfigDict(extra="ignore")

    integration_id: str
    relevance_score: float
    # Read by retrieve_tools to label its integration: entries; the store does not return it yet.
    name: str | None = None


class IntegrationToolsRecord(BaseModel):
    """Projected {integration_id, name, icon_url, tools} for the global MCP tool roll-up."""

    model_config = ConfigDict(extra="ignore")

    integration_id: str
    name: str | None = None
    icon_url: str | None = None
    tools: list[StoredIntegrationTool] = Field(default_factory=list)


class ComposioConfigDoc(BaseModel):
    """The Composio auth config and toolkit a stored integration runs on."""

    auth_config_id: str
    toolkit: str


class Integration(ConnectionAuth, Document):
    """A row of the integrations table: a custom or published integration, addressed by integration_id.

    Platform integrations from OAUTH_INTEGRATIONS (code) are hydrated at runtime, not stored here.
    """

    integration_id: NonBlankStr = Field(..., description="Unique identifier for the integration")
    name: str = Field(..., description="Display name")
    description: str = Field(..., description="User-facing description")
    category: str = Field(..., description="e.g., productivity, communication, developer")

    # Management and source
    managed_by: ManagedBy = Field(..., description="Which system manages the integration")
    source: Literal["platform", "custom"] = Field(
        default="custom", description="Platform (from code) or custom (user-created)"
    )

    # Visibility and ownership
    is_public: bool = Field(default=False, description="Visible in public marketplace")
    created_by: str | None = Field(
        default=None, description="The creating user's id; None once that account is deleted"
    )

    # Publishing metadata
    published_at: datetime | None = Field(
        default=None, description="When integration was published to marketplace"
    )
    # Human-readable unique slug, written at publish time; absent until published. Creator
    # info (name/picture) is not stored here: it is joined from users at read time.
    slug: str | None = None

    # Configuration (one of these based on managed_by)
    mcp_config: MCPConfig | None = None
    composio_config: ComposioConfigDoc | None = None  # ty: ignore[incompatible-mutable-override]  # the stored shape of the catalogue's config; nothing writes it through the base
    connector_config: StoredConnectorSpec | None = None  # ty: ignore[incompatible-mutable-override]  # the stored shape of the catalogue's spec; nothing writes it through the base
    # When a verify call last proved this connector's spec works; cleared when its spec changes (trust_fingerprint).
    connector_verified_at: datetime | None = None

    # Frontend display metadata
    tools: list[StoredIntegrationTool] = Field(
        default_factory=list, description="Tool list for frontend display only"
    )
    icon_url: str | None = Field(
        default=None, description="Favicon URL fetched from MCP server subdomain"
    )
    display_priority: Int32 = Field(default=0, description="Higher priority shows first")
    is_featured: bool = Field(default=False, description="Show in featured section")

    # LLM-generated marketplace detail content (use cases, how-it-works, FAQs).
    # Generated at publish time; absent until then (frontend falls back to generic copy).
    content: IntegrationContent | None = None

    # Timestamps
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None

    def connector_card(self) -> ConnectorCardInfo | None:
        """What this connector's connect card shows; None for an MCP or Composio integration."""
        if self.connector_config is None:
            return None
        return ConnectorCardInfo.from_spec(  # pragma: no mutate — None reads as False
            self.connector_config, from_catalog=False
        )

    model_config = ConfigDict(extra="ignore", json_encoders={datetime: lambda v: v.isoformat()})

    @model_validator(mode="after")
    def _tools_are_named_once(self) -> "Integration":
        names = [tool.name for tool in self.tools]
        if len(names) != len(set(names)):
            raise ValueError("an integration lists each tool once, by name")
        return self

    @model_validator(mode="after")
    def _connector_carries_its_spec(self) -> "Integration":
        is_connector = self.source == "custom" and self.managed_by == MANAGED_BY_CONNECTOR
        if is_connector != (self.connector_config is not None):
            raise ValueError("a custom connector carries its spec, and nothing else does")
        if self.connector_verified_at is not None and not is_connector:
            raise ValueError("only a connector is verified")
        return self


class _Shared(Protocol):
    @property
    def source(self) -> str: ...
    @property
    def connector_config(self) -> ConnectorSpec | None: ...
    @property
    def created_by(self) -> str | None: ...
    @property
    def is_public(self) -> bool: ...


def withdrawn_for(integration: _Shared, user_id: str) -> bool:
    """Say whether this is a connector someone else published and no longer publishes."""
    return (
        integration.source == "custom"
        and integration.connector_config is not None
        and integration.created_by != user_id
        and not integration.is_public
    )


def connector_tools(spec: ConnectorSpec) -> list[StoredIntegrationTool]:
    """The one tool every connector lists: run_connector, described by what the spec can do."""
    return [StoredIntegrationTool(name=RUN_CONNECTOR_TOOL, description=spec.capability)]


class ApprovedConnector(BaseModel):
    """The connector a user's connect approved, kept whole so it outlives its publisher's copy."""

    name: str
    description: str
    icon_url: str | None = None
    # None for a catalog connector: GAIA publishes those and never withdraws one.
    publisher_id: str | None = None
    spec: StoredConnectorSpec

    def as_integration(self, integration_id: str) -> Integration:
        """Read the approved copy as the connector it was, private to the user who kept it."""
        return Integration(
            integration_id=integration_id,
            name=self.name,
            description=self.description,
            category=CONNECTOR_CATEGORY,
            managed_by=MANAGED_BY_CONNECTOR,
            created_by=self.publisher_id,
            connector_config=self.spec,
            tools=connector_tools(self.spec),
            icon_url=self.icon_url,
        )


class IntegrationUpdate(BaseModel):
    """The fields a custom integration edit sets (update_custom_integration); updated_at is stamped."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    mcp_config: MCPConfig | None = None
    connector_config: ConnectorSpec | None = None
    connector_verified_at: datetime | None = None
    updated_at: datetime | None = None


class CreatorInfo(BaseModel):
    """Creator name and picture joined from users in the marketplace reads."""

    name: str | None = None
    picture: str | None = None


class IntegrationWithCreator(Integration):
    """An integration with its creator and clone count joined (public detail and community listings); creator is None once deleted."""

    creator: CreatorInfo | None = None
    clone_count: int = Field(
        default=0, description="Users other than the creator holding this integration"
    )


class UserIntegration(BaseModel):
    """
    User integration document model for the user_integrations table.

    Tracks which integrations a user has added to their workspace
    and their connection status.
    """

    user_id: str = Field(..., description="User's ObjectId as string")
    integration_id: str = Field(..., description="Reference to integration")
    status: IntegrationStatus = Field(
        IntegrationStatus.CREATED,
        description=(
            "'created' = added but not authenticated, 'connected' = ready to use, "
            "'expired' = was connected but the upstream grant died"
        ),
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    connected_at: datetime | None = Field(None, description="When OAuth/auth was completed")

    model_config = ConfigDict(json_encoders={datetime: lambda v: v.isoformat()})


class ConnectStep(BaseModel):
    """A connect connect_integration starts; account is the expired one a reconnect signs back in."""

    model_config = ConfigDict(frozen=True)

    mode: ConnectMode
    account: IntegrationAccount | None = None


class ConnectKind(StrEnum):
    """What connecting an integration by name came to."""

    # Nothing to do: the integration is added and signed in.
    ALREADY_CONNECTED = "already_connected"
    # The user must sign in: carries the integration, mode and account for the connect card.
    NEEDS_CONNECTION = "needs_connection"
    # No sign-in starts and the message says why (account limit, which account, one account only).
    NOT_STARTED = "not_started"
    NEEDS_SERVER_URL = "needs_server_url"
    REJECTED = "rejected"
    CUSTOM_CONNECTED = "custom_connected"
    # Saved but the first connect failed; it can be retried.
    CUSTOM_FAILED = "custom_failed"


class ConnectOutcome(BaseModel):
    """What connect-by-name decided, for the tool layer to present.

    Never carries a secret or an OAuth URL: those are collected by the secure connect card.
    """

    kind: ConnectKind
    integration_name: str
    message: str
    integration_id: str | None = None
    tools_count: int | None = None
    mode: ConnectMode = ConnectMode.CONNECT
    account: IntegrationAccount | None = None


class UserIntegrationDocument(OwnedDocument):
    """Storage model for the ``user_integrations`` table — one row per
    ``(user_id, integration_id)`` (unique index). The row id is
    incidental; access is always by the business pair."""

    integration_id: NonBlankStr
    status: IntegrationStatus = IntegrationStatus.CREATED
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    connected_at: datetime | None = None
    #: When the stored status was last confirmed against the provider. Null is
    #: "never verified" (legacy rows); the reconciler fills it.
    last_verified_at: datetime | None = None
    expired_at: datetime | None = None
    expired_reason: str | None = None
    # The post-connect tool discovery of an MCP; None when no connect ever reported one.
    tools_setup: ToolsSetup | None = None
    # Why GAIA could not read it the last time it tried; None while it reads.
    read_issue: ReadIssue | None = None
    read_issue_at: datetime | None = None
    # When GAIA first read it; None until it has.
    first_read_at: datetime | None = None
    # Composio integrations only: every connected account, oldest first, and the
    # GAIA id of the one tools act as when the caller names none.
    accounts: list[IntegrationAccount] = Field(default_factory=list)
    primary_account_id: str | None = None
    # A connector only: the connector as the user's connect approved it.
    approved_connector: ApprovedConnector | None = None

    def approves_connector(self, spec: ConnectorSpec, *, shipped: bool) -> bool:
        """Say whether this connection is live and its connect covers spec."""
        return self.status == IntegrationStatus.CONNECTED and self.covers_connector(
            spec, shipped=shipped
        )

    @property
    def is_connector_to_reconnect(self) -> bool:
        """Whether this is a connector the user connected and has not disconnected since."""
        return self.approved_connector is not None and self.status in (
            IntegrationStatus.CONNECTED,
            IntegrationStatus.EXPIRED,
        )

    def covers_connector(self, spec: ConnectorSpec, *, shipped: bool) -> bool:
        """Say whether the user's last connect covers spec, live or not.

        A connector someone else can edit is covered as the exact spec approved; one GAIA ships, as
        long as the credential still goes to the same places.
        """
        if self.approved_connector is None:
            return False
        approved = self.approved_connector.spec
        if shipped:
            return approved.reach_fingerprint() == spec.reach_fingerprint()
        return approved.trust_fingerprint() == spec.trust_fingerprint()

    def frozen_connector(self, published: bool) -> ApprovedConnector | None:
        """Return the approved copy this user runs once its publisher stopped publishing it.

        None for a catalog connector, the user's own, or one its publisher still publishes.
        """
        approved = self.approved_connector
        if approved is None or approved.publisher_id in (None, self.user_id) or published:
            return None
        return approved

    @model_validator(mode="after")
    def _accounts_are_distinct(self) -> "UserIntegrationDocument":
        ids = [account.id for account in self.accounts]
        provider_ids = [account.connected_account_id for account in self.accounts]
        if len(ids) != len(set(ids)) or len(provider_ids) != len(set(provider_ids)):
            raise ValueError("an account appears once, by its id and by the provider's")
        return self

    def find_account(self, account_id: str) -> IntegrationAccount | None:
        """The account GAIA knows by account_id."""
        return next((a for a in self.accounts if a.id == account_id), None)

    def find_provider_account(self, connected_account_id: str) -> IntegrationAccount | None:
        """The account the provider knows by connected_account_id (webhooks, callbacks, errors)."""
        return next(
            (a for a in self.accounts if a.connected_account_id == connected_account_id), None
        )


class UserIntegrationUpdate(BaseModel):
    """Typed fields to set on a user-integration record (the auth transition)."""

    model_config = ConfigDict(extra="forbid")

    status: IntegrationStatus | None = None
    connected_at: datetime | None = None
    last_verified_at: datetime | None = None
    expired_at: datetime | None = None
    expired_reason: str | None = None


class AddUserIntegrationRequest(BaseModel):
    """Request to add an integration to user's workspace."""

    integration_id: str = Field(..., description="ID of integration to add")


class CreateCustomIntegrationRequest(BaseModel):
    """Request to create a custom MCP integration."""

    name: str = Field(..., min_length=1, max_length=100)
    # default= (not positional) so the checker's pydantic plugin treats these as
    # optional at construction — callers may omit them.
    description: str | None = Field(default=None, max_length=500)
    category: str = Field(default="custom")
    server_url: str = Field(..., description="MCP server URL")
    requires_auth: bool = Field(default=False)
    auth_type: Literal["none", "oauth", "bearer"] | None = Field(default=None)
    bearer_token: str | None = Field(default=None)


class UpdateCustomIntegrationRequest(BaseModel):
    """Request to update a custom integration (partial update)."""

    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, min_length=1, max_length=500)
    server_url: str | None = None
    requires_auth: bool | None = None
    auth_type: Literal["none", "oauth", "bearer"] | None = None


class IntegrationResponse(BaseModel):
    """Integration details for API responses."""

    model_config = ConfigDict(populate_by_name=True, alias_generator=to_camel)

    integration_id: str
    name: str
    description: str
    category: str
    managed_by: ManagedBy
    source: Literal["platform", "custom"]
    is_featured: bool
    display_priority: int

    # Config details (optional, depends on managed_by)
    requires_auth: bool = False
    auth_type: Literal["none", "oauth", "bearer"] | None = None

    # Tool metadata for frontend display
    tools: list[StoredIntegrationTool] = Field(default_factory=list)

    # Icon URL for custom integrations (favicon from MCP server)
    icon_url: str | None = None

    # Custom integration fields
    is_public: bool | None = None
    # excluded: this model is the public marketplace body, and a user id is not public
    created_by: str | None = Field(default=None, exclude=True)

    # Publishing metadata (for public integrations)
    published_at: datetime | None = None
    clone_count: int = 0
    slug: str | None = None
    # Creator info (populated via aggregation from users collection)
    creator: dict[str, str | None] | None = None
    connector: ConnectorCardInfo | None = None

    @classmethod
    def from_integration(
        cls, integration: Integration, clone_count: int = 0
    ) -> "IntegrationResponse":
        """Convert Integration model to response; clone_count is known only for a marketplace read."""
        requires_auth = False
        auth_type = None

        if integration.mcp_config:
            requires_auth = integration.mcp_config.requires_auth
            auth_type = integration.mcp_config.auth_type or ("oauth" if requires_auth else "none")
        elif integration.connector_config:
            requires_auth = True
            auth_type = "bearer"

        # Compute slug at runtime (not stored in DB)
        slug = generate_integration_slug(
            name=integration.name,
            category=integration.category,
        )

        return cls(
            integration_id=integration.integration_id,
            name=integration.name,
            description=integration.description,
            category=integration.category,
            managed_by=integration.managed_by,
            source=integration.source,
            is_featured=integration.is_featured,
            display_priority=integration.display_priority,
            requires_auth=requires_auth,
            auth_type=auth_type,
            tools=integration.tools,
            icon_url=integration.icon_url,
            is_public=integration.is_public,
            created_by=integration.created_by,
            published_at=integration.published_at,
            clone_count=clone_count,
            slug=slug,
            connector=integration.connector_card(),
        )

    @classmethod
    def from_oauth_integration(cls, oauth_int: OAuthIntegration) -> "IntegrationResponse":
        """Convert OAuthIntegration from config to response."""
        requires_auth = False
        auth_type = None

        if oauth_int.mcp_config:
            requires_auth = oauth_int.mcp_config.requires_auth
            auth_type = "oauth" if requires_auth else "none"
        elif oauth_int.composio_config:
            requires_auth = True
            auth_type = "oauth"

        return cls(
            integration_id=oauth_int.id,
            name=oauth_int.name,
            description=oauth_int.description,
            category=oauth_int.category,
            managed_by=oauth_int.managed_by,
            source="platform",
            is_featured=oauth_int.is_featured,
            display_priority=oauth_int.display_priority,
            requires_auth=requires_auth,
            auth_type=cast(AuthType, auth_type) if auth_type else None,
            tools=[],  # Platform tools are loaded live, not stored
            slug=oauth_int.id,  # Platform integrations use ID as slug
        )


class UserIntegrationResponse(BaseModel):
    """User integration with hydrated integration details."""

    model_config = ConfigDict(populate_by_name=True, alias_generator=to_camel)

    integration_id: str
    status: IntegrationStatus
    created_at: datetime
    connected_at: datetime | None = None
    last_verified_at: datetime | None = None
    expired_at: datetime | None = None
    tools_setup: ToolsSetup | None = None
    read_issue: ReadIssue | None = None
    # A connector someone else published and no longer publishes; the user keeps their approved copy.
    no_longer_published: bool = False

    # Hydrated integration details
    integration: IntegrationResponse


class MarketplaceResponse(BaseModel):
    """Response for marketplace listing."""

    featured: list[IntegrationResponse] = Field(default_factory=list)
    integrations: list[IntegrationResponse] = Field(default_factory=list)
    total: int = 0


class UserIntegrationsListResponse(BaseModel):
    """Response for user's integrations listing."""

    integrations: list[UserIntegrationResponse] = Field(default_factory=list)
    total: int = 0


# TypedDicts for integration tool LLM responses

IntegrationFindSource = Literal["platform", "custom", "public", "composio"]
IntegrationFindStatus = IntegrationStatus | Literal["not_connected", "not_added", "needs_setup"]


class CatalogueApp(BaseModel):
    """What one app of GAIA's own catalogues says in the integrations table."""

    integration_id: NonBlankStr
    name: str
    description: str
    category: str
    managed_by: ManagedBy
    icon_url: str | None = None
    content: IntegrationContent | None = None


class WrittenPage(BaseModel):
    """An app with a marketplace page of its own."""

    model_config = ConfigDict(populate_by_name=True, alias_generator=to_camel)

    integration_id: str
    name: str
    description: str
    updated_at: datetime


class FoundIntegration(TypedDict):
    """One `find_integrations` hit. `not_added` marks public/Composio hits the
    user does not have yet; for `composio` hits `id` is the toolkit slug."""

    id: str
    name: str
    description: str
    category: str
    source: IntegrationFindSource
    status: IntegrationFindStatus
    slug: str | None
    icon_url: str | None
    # Other integrations for the same provider; the hit above is the one to connect.
    alternatives: NotRequired[list[str]]


class FindIntegrationsResult(TypedDict):
    """Result of `find_integrations`: the user's own integrations first (connected
    first), then marketplace and Composio hits they could add."""

    integrations: list[FoundIntegration]
    truncated: bool
    query: str
