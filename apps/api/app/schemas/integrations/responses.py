"""Integration response models with camelCase aliases."""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field
from pydantic.alias_generators import to_camel

from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.constants.integrations import (
    IntegrationCategory,
    IntegrationConnectionState,
    IntegrationStatus,
    ReadIssue,
    ToolsSetup,
)
from app.models.connector_cards import (
    ConnectorCardInfo,
    MethodCard,
    connect_methods,
)
from app.models.integration_models import WrittenPage
from app.models.oauth_models import IntegrationContent, IntegrationOrigin, ManagedBy
from app.schemas.common import ResponseModel, SuccessResponse


# Base model that auto-converts snake_case to camelCase for JSON serialization
class CamelModel(BaseModel):
    """Base that serializes snake_case fields as camelCase."""

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=to_camel,
    )


class IntegrationConfigItem(CamelModel):
    """One integration in the platform's integration catalog."""

    id: str
    name: str
    description: str
    category: IntegrationCategory | str
    provider: str
    available: bool
    is_special: bool
    display_priority: int
    included_integrations: list[str]
    is_featured: bool
    managed_by: ManagedBy
    auth_type: Literal["none", "oauth", "bearer"] | None = None
    requires_auth: bool = False
    source: Literal["platform"] = "platform"
    slug: str  # For platform integrations, this is the same as id
    # "instance"/"user": a Composio toolkit an admin enabled or a user added; no hand-written tools or triggers.
    origin: IntegrationOrigin = "code"
    icon_url: str | None = None
    connector: ConnectorCardInfo | None = None


class IntegrationsConfigResponse(BaseModel):
    """The platform's integration catalog."""

    integrations: list[IntegrationConfigItem]


class IntegrationSuccessResponse(SuccessResponse, CamelModel):
    """A successful action on one integration."""

    integration_id: str


class AddUserIntegrationResponse(SuccessResponse, CamelModel):
    """An integration added to the user's workspace, and its connection state."""

    integration_id: str
    connection_status: IntegrationStatus


class CustomIntegrationConnectionResult(CamelModel):
    """How connecting a newly created custom integration went."""

    status: Literal[
        IntegrationStatus.CREATED, IntegrationStatus.CONNECTED, "requires_oauth", "failed"
    ]
    tools_count: int | None = None
    oauth_url: str | None = None
    error: str | None = None


class CreateCustomIntegrationResponse(SuccessResponse, CamelModel):
    """A created custom integration and its first connection attempt."""

    integration_id: str
    name: str
    connection: CustomIntegrationConnectionResult


class IntegrationTool(BaseModel):
    """One tool an integration exposes."""

    name: str
    description: str | None = None
    # HIL default: this tool is gated (irreversible) unless the user overrides it.
    # Only meaningful for curated Composio toolkits; MCP tools always report False
    # (their gating is resolved at runtime by the classifier, not pre-known here).
    destructive: bool = False


class IntegrationToolApproval(IntegrationTool):
    """A tool with the key its per-tool approval override is stored under."""

    approval_key: str = Field(
        description="Key the user's per-tool approval override is stored under; send it back unchanged."
    )
    rule_value: str | None = Field(
        default=None,
        description="The value of the tool's gate-computed argument this row's rule covers (send, submit, ...); null when it covers the whole tool.",
    )


class IntegrationResponse(CamelModel):
    """Integration details for API responses."""

    integration_id: str
    name: str
    description: str
    category: str
    managed_by: ManagedBy
    source: Literal["platform", "custom"]
    is_featured: bool
    display_priority: int
    requires_auth: bool = False
    auth_type: Literal["none", "oauth", "bearer"] | None = None
    tools: list[IntegrationTool] = []
    icon_url: str | None = None
    is_public: bool | None = None
    created_by: str | None = None

    # Publishing fields
    published_at: datetime | None = None
    clone_count: int = 0
    slug: str | None = None  # Computed at runtime via generate_integration_slug
    # Creator info (populated via aggregation from users collection)
    creator: "CommunityIntegrationCreator | None" = None


class MarketplaceResponse(BaseModel):
    """The integration marketplace: featured and all listed integrations."""

    featured: list[IntegrationResponse] = []
    integrations: list[IntegrationResponse] = []
    total: int = 0


# A catalog integration the user never added has no record, so no IntegrationStatus.
MyIntegrationStatus = IntegrationStatus | Literal["not_connected"]


class MyIntegrationItem(CamelModel):
    """One integration as it pertains to the current user: catalog metadata plus
    their connection `status`, without the heavy per-tool schemas (only `tool_count`).
    Fetch full tools on demand from `GET /integrations/{id}/tools`.
    """

    id: str
    name: str
    description: str
    category: str
    source: Literal["platform", "custom"]
    managed_by: ManagedBy
    status: MyIntegrationStatus
    # When the upstream grant died, so the UI can say how long it has been broken.
    expired_at: datetime | None = None
    # When the stored status was last confirmed against the provider.
    last_verified_at: datetime | None = None

    @computed_field
    @property
    def connection_state(self) -> IntegrationConnectionState:
        """The state every surface renders; a connector added but never connected is not a pending sign-in."""
        match self.status:
            case IntegrationStatus.CONNECTED:
                return IntegrationConnectionState.CONNECTED
            case IntegrationStatus.EXPIRED:
                return IntegrationConnectionState.EXPIRED
            case IntegrationStatus.CREATED if self.managed_by != MANAGED_BY_CONNECTOR:
                return IntegrationConnectionState.PENDING
            case _:
                return IntegrationConnectionState.DISCONNECTED

    @computed_field
    @property
    def connect_methods(self) -> list[MethodCard]:
        """The ways to connect, best first, for a connector and a bearer MCP server alike."""
        return connect_methods(self.connector, self.auth_type)

    @computed_field
    @property
    def disconnect_removes(self) -> bool:
        """Whether disconnecting also removes it: a custom MCP goes, a connector stays to reconnect.

        A connector no longer published goes too: nobody can add it again.
        """
        return self.source == "custom" and (
            self.managed_by != MANAGED_BY_CONNECTOR or self.no_longer_published
        )

    requires_auth: bool = False
    auth_type: Literal["none", "oauth", "bearer"] | None = None
    is_featured: bool = False
    display_priority: int = 0
    available: bool = True
    # A Composio integration with no auth config on this instance; Connect cannot work.
    instance_setup_required: bool = False
    icon_url: str | None = None
    slug: str | None = None
    origin: IntegrationOrigin = "code"
    tool_count: int = 0
    # Where the post-connect tool discovery stands; the UI waits only while it is running.
    tools_setup: ToolsSetup | None = None
    # Why GAIA could not read it the last time it tried; None while it reads.
    read_issue: ReadIssue | None = None
    # Custom-integration fields (None/0 for platform entries).
    is_public: bool | None = None
    created_by: str | None = None
    published_at: datetime | None = None
    clone_count: int = 0
    creator: "CommunityIntegrationCreator | None" = None
    connector: ConnectorCardInfo | None = None
    # A connector someone else published and no longer publishes; the user keeps their approved copy.
    no_longer_published: bool = False


class MyIntegrationsResponse(ResponseModel):
    """The full integration catalog personalized for one user (platform + their own custom), each with its connection status."""

    integrations: list[MyIntegrationItem] = Field(default_factory=list)
    total: int = 0


class AddableAppsResponse(ResponseModel):
    """One page of the apps the user can still add."""

    items: list[MyIntegrationItem]
    total: int = Field(description="Matches across all pages")


class AddableAppCategory(ResponseModel):
    """One category's apps the user can still add."""

    category: IntegrationCategory
    total: int
    first: list[MyIntegrationItem] = Field(description="The first few, most used first")


class AddableAppCategoriesResponse(ResponseModel):
    """Every category that holds an app the user can still add."""

    categories: list[AddableAppCategory]


class WrittenPagesResponse(ResponseModel):
    """Every app beyond the published ones that has a marketplace page of its own."""

    pages: list[WrittenPage]


class ConnectorToolGroup(StrEnum):
    RUNS_FREELY = "runs_freely"
    ASKS_FIRST = "asks_first"
    ALWAYS_ALLOWED = "always_allowed"


class ConnectorToolEntry(BaseModel):
    """One command or endpoint a connector runs, and how GAIA treats it for this user."""

    name: str
    group: ConnectorToolGroup
    command: str | None = Field(
        default=None,
        description="The raw command or endpoint behind a worded row, or its other spellings.",
    )
    approval_key: str | None = Field(
        default=None,
        description="Key of the user's stored approval for this row; clearing it revokes the choice.",
    )


class IntegrationToolsResponse(CamelModel, ResponseModel):
    """Full tool list for a single integration (catalog data, on demand)."""

    integration_id: str
    tools: list[IntegrationToolApproval] = []
    # A connector only: its commands or endpoints grouped by how they run for this user.
    connector_tools: list[ConnectorToolEntry] = []
    count: int = 0


class ConnectIntegrationResponse(ResponseModel, CamelModel):
    """The outcome of starting an integration's connect flow."""

    status: Literal["connected", "redirect", "error"]
    integration_id: str
    name: str
    message: str | None = None
    tools_count: int | None = None
    redirect_url: str | None = None
    error: str | None = None
    # Who the key signed in as, when a connector's verify call named the account.
    account_label: str | None = None
    # The service itself refused the key, so the form clears it; any other error keeps what was typed.
    credential_refused: bool = False


class ConnectHandbackResponse(ResponseModel, CamelModel):
    """The integration a sign-in handed back to the phone app connected."""

    integration_id: str


class PublishIntegrationResponse(SuccessResponse, CamelModel):
    """A custom integration published to the marketplace."""

    integration_id: str
    public_url: str


class UnpublishIntegrationResponse(SuccessResponse, CamelModel):
    """A custom integration removed from the marketplace."""

    integration_id: str


class CommunityIntegrationCreator(CamelModel):
    """Creator info for community integration display."""

    name: str | None = None
    picture: str | None = None


class CommunityIntegrationItem(ResponseModel, CamelModel):
    """Integration item for community marketplace listing."""

    integration_id: str
    slug: str
    name: str
    description: str
    category: str
    icon_url: str | None = None
    clone_count: int = 0
    tool_count: int = 0
    tools: list[IntegrationTool] = []
    published_at: datetime | None = None
    creator: CommunityIntegrationCreator | None = None


class CommunityListResponse(ResponseModel):
    """Response for community marketplace listing."""

    integrations: list[CommunityIntegrationItem] = Field(default_factory=list)
    total: int = 0
    has_more: bool = False


class MCPConfigDetail(CamelModel):
    """MCP config for public display."""

    server_url: str | None = None
    requires_auth: bool = False
    auth_type: Literal["none", "oauth", "bearer"] | None = None


class SimilarApp(CamelModel):
    """An app that does a similar job, as its card on another app's page shows it."""

    integration_id: str
    slug: str
    name: str
    description: str
    category: str
    icon_url: str | None = None


class PublicIntegrationDetailResponse(CamelModel):
    """Full public integration details for public pages (SEO/sharing)."""

    integration_id: str
    slug: str
    name: str
    description: str
    category: str
    icon_url: str | None = None

    # Creator info (nested object populated via aggregation from users collection)
    creator: CommunityIntegrationCreator | None = None

    # MCP config for public display (nested object for frontend compatibility)
    mcp_config: MCPConfigDetail | None = None

    tools: list[IntegrationTool] = []

    # Stats
    clone_count: int = 0
    tool_count: int = 0
    published_at: datetime | None = None

    # Source type (platform or custom)
    source: Literal["platform", "custom"] | None = None
    # Where a platform integration comes from; None for a community one.
    origin: IntegrationOrigin | None = None
    auth_type: Literal["none", "oauth", "bearer"] | None = None
    # What a connector's connect card shows; None for anything else.
    connector: ConnectorCardInfo | None = None

    # Rich content — only present for native (platform) integrations
    content: IntegrationContent | None = None

    # Closest first; empty for a community integration.
    similar: list[SimilarApp] = []

    @computed_field
    @property
    def connect_methods(self) -> list[MethodCard]:
        """The ways to connect, best first, for a connector and a bearer MCP server alike."""
        return connect_methods(self.connector, self.auth_type)


class AddIntegrationResponse(ResponseModel, CamelModel):
    """Response for adding a public integration to user's workspace."""

    integration_id: str
    name: str
    status: Literal["connected", "redirect", "error"]
    message: str = "Integration added successfully"
    redirect_url: str | None = None
    tools_count: int | None = None
    error: str | None = None
    # As ConnectIntegrationResponse.credential_refused.
    credential_refused: bool = False


class SearchIntegrationItem(CamelModel):
    """Integration item in search results."""

    integration_id: str
    slug: str
    name: str
    description: str
    category: str
    relevance_score: float
    clone_count: int = 0
    tool_count: int = 0
    icon_url: str | None = None


class SearchIntegrationsResponse(BaseModel):
    """Response for semantic search of integrations."""

    integrations: list[SearchIntegrationItem] = []
    query: str


class ConnectLinkPreviewResponse(ResponseModel):
    """What a connect link will connect, shown before the user spends it."""

    integration_id: str
    integration_name: str
    icon_url: str | None = None
    account_email: str | None = Field(description="The GAIA account's email, masked")
    signed_in_as: str | None = Field(
        description="The visitor's own email, when signed in to a GAIA account the link is not for"
    )
    confirm_token: str | None = Field(
        description="Posted back once by Continue; null for a visitor the link is not for"
    )
