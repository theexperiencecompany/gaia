"""OAuth integration models."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator
from pydantic.alias_generators import to_camel
from typing_extensions import TypedDict

from app.constants.auth import EMAIL_CODE_PATTERN
from app.constants.hil_tool_names import asks_by_name
from app.constants.integrations import ConnectEntry
from app.models.auth_models import NormalizedEmail
from app.models.connector_models import ConnectorSpec
from app.models.document_models import OwnedDocument
from app.models.mcp_config import (
    AuthType,
    ComposioConfig,
    MCPConfig,
    ProviderMetadataConfig,
    SubAgentConfig,
)
from app.models.trigger_config import TriggerConfig


class MCPAuthType(StrEnum):
    """How an MCP integration authenticates."""

    NONE = "none"
    OAUTH = "oauth"
    BEARER = "bearer"
    CONNECTOR = "connector"


class MCPCredentialStatus(StrEnum):
    """Where a user's MCP connection stands."""

    PENDING = "pending"
    CONNECTED = "connected"
    ERROR = "error"


class OAuthStateData(TypedDict):
    """The OAuth state a callback consumes from Redis; validation rejects a missing or empty field.

    The last four are the exception: empty when the connect that minted the state had none.
    """

    user_id: Annotated[str, StringConstraints(min_length=1)]
    redirect_path: Annotated[str, StringConstraints(min_length=1)]
    integration_id: Annotated[str, StringConstraints(min_length=1)]
    connected_account_id: str
    #: The way in (ConnectEntry), for the log of a refused finish.
    started_from: str
    #: Digest of the cookie GAIA's connect link left in the browser it was opened in.
    browser_proof: str
    #: The GAIA account a reconnect brings back to life.
    replaces_account_id: str


class WebLoginState(BaseModel):
    """What a web sign-in keeps under its state until WorkOS sends the browser back."""

    return_url: str
    #: Digest of the cookie left in the browser that started it.
    browser_proof: str


@dataclass(frozen=True)
class ConnectStart:
    """How a connection was started, kept with its OAuth state until it is finished."""

    entry: ConnectEntry = ConnectEntry.WEB
    browser_nonce: str = ""
    replaces_account_id: str = ""
    #: Answer with GAIA's own connect link, for an app whose browser has no session.
    through_link: bool = False


class IntegrationHowItWorksStep(BaseModel):
    """A single step in the 'How it works' section."""

    title: str
    body: str


class IntegrationFAQ(BaseModel):
    """A single FAQ entry for the integration detail page."""

    question: str
    answer: str


class IntegrationAction(BaseModel):
    """One thing an app can do, as its page lists it before anyone has connected the app."""

    name: str
    description: str


class IntegrationContent(BaseModel):
    """Rich marketplace content shown only on the integration detail page.

    Serializes with camelCase aliases (use_cases -> useCases, how_it_works ->
    howItWorks) so the nested object matches the camelCase contract the rest of
    the public integration response already uses; without this the frontend
    receives snake_case keys and silently falls back to generic content.
    """

    model_config = ConfigDict(populate_by_name=True, alias_generator=to_camel)

    # What stops being the reader's job, and what the app is; written for the apps beyond the hand-made pages.
    headline: str | None = None
    intro: str | None = None
    use_cases: list[str] = []
    how_it_works: list[IntegrationHowItWorksStep] = []
    faqs: list[IntegrationFAQ] = []
    actions: list[IntegrationAction] = []


ManagedBy = Literal["composio", "mcp", "internal", "connector"]
IntegrationOrigin = Literal["code", "instance", "user", "directory"]


class ConnectionAuth:
    """How connecting an integration authenticates, read off its MCP, Composio or connector config."""

    mcp_config: MCPConfig | None
    composio_config: object | None
    connector_config: object | None

    @property
    def requires_auth(self) -> bool:
        """Whether connecting this integration makes the user authenticate."""
        if self.mcp_config:
            return self.mcp_config.requires_auth
        return self.composio_config is not None or self.connector_config is not None

    @property
    def auth_type(self) -> AuthType | None:
        """How a connection authenticates; None when there is nothing to connect."""
        if self.mcp_config:
            return self.mcp_config.auth_type or (
                "oauth" if self.mcp_config.requires_auth else "none"
            )
        if self.connector_config:
            return "bearer"
        return "oauth" if self.composio_config else None


class OAuthIntegration(ConnectionAuth, BaseModel):
    """OAuth integration configuration."""

    id: str
    name: str
    description: str
    category: str
    provider: str
    available: bool = True
    is_special: bool = False
    display_priority: int = 0
    included_integrations: list[str] = []
    is_featured: bool = False
    short_name: str | None = None
    #: Ids this integration was stored under before a rename; old connection records carry them.
    legacy_ids: list[str] = []
    managed_by: ManagedBy
    composio_config: ComposioConfig | None = None  # ty: ignore[incompatible-mutable-override]  # the catalogue's own config; nothing writes it through the base
    mcp_config: MCPConfig | None = None
    connector_config: ConnectorSpec | None = None  # ty: ignore[incompatible-mutable-override]  # the catalogue's own spec; nothing writes it through the base
    # Error codes this MCP server puts in a tool result's body for a token it rejects
    # (PostHog: INVALID_API_KEY), where another server would answer 401.
    result_auth_error_codes: tuple[str, ...] = ()
    # Tool names/slugs this integration's HIL gate treats as destructive (e.g.
    # GMAIL_SEND_EMAIL). None = uncurated: the HIL LLM classifier resolves each
    # tool at gate time and fails closed. A list (possibly empty) = reviewed: read it
    # through asks_first, which also decides the tools nobody listed.
    destructive_tools: list[str] | None = None
    associated_triggers: list[TriggerConfig] = []
    subagent_config: SubAgentConfig | None = None
    metadata_config: ProviderMetadataConfig | None = None
    content: IntegrationContent | None = None
    # "instance": a Composio toolkit this instance's admin enabled; "user": one a user added;
    # "directory": a server of the MCP directory, which no list of the catalog holds.
    origin: IntegrationOrigin = "code"
    icon_url: str | None = None
    # The provider's own domain, set where a catalog connector reaches the same provider.
    provider_domain: str | None = None

    def asks_first(self, tool_name: str) -> bool | None:
        """Whether the reviewed app's tool asks the user first; None when nobody reviewed the app."""
        if self.destructive_tools is None:
            return None
        toolkit = self.composio_config.toolkit if self.composio_config else self.id
        return tool_name in self.destructive_tools or asks_by_name(toolkit, tool_name)

    @property
    def provider_key(self) -> str:
        """Name the provider this reaches; integrations sharing it show one connect card per run."""
        if self.connector_config is not None:
            return self.connector_config.provider_domain
        return self.provider_domain or self.id

    @model_validator(mode="after")
    def _enforce_composio_invariant(self) -> "OAuthIntegration":
        # provider_subagents.py selects the Composio branch via managed_by ==
        # "composio" and expects composio_config to be set; pin the bidirectional
        # invariant so a future entry can't silently skip Composio registration.
        if self.composio_config is not None and self.managed_by != "composio":
            raise ValueError(
                f"Integration {self.id!r} sets composio_config but "
                f"managed_by={self.managed_by!r}; expected 'composio'."
            )
        if self.managed_by == "composio" and self.composio_config is None:
            raise ValueError(
                f"Integration {self.id!r} has managed_by='composio' but no composio_config."
            )
        if (self.managed_by == "connector") != (self.connector_config is not None):
            raise ValueError(
                f"Integration {self.id!r}: a connector sets connector_config and nothing else does."
            )
        # Available with an empty auth_config_id would mint Connect Links against
        # an empty Composio config; staged integrations keep available=False. An
        # instance toolkit's auth config lives in the instance store, never here.
        if (
            self.origin == "code"
            and self.available
            and self.composio_config
            and not self.composio_config.auth_config_id
        ):
            raise ValueError(
                f"Integration {self.id!r} is available but has no Composio auth_config_id; "
                "set it from the Composio dashboard or keep available=False."
            )
        return self


class MobileLoginUrlResponse(BaseModel):
    """The hosted authorization URL a mobile client should open."""

    url: str


class EmailCodeRequest(BaseModel):
    """The address a sign-in code goes to."""

    email: NormalizedEmail


class EmailCodeSignInRequest(EmailCodeRequest):
    """A sign-in code, with the address it was mailed to."""

    code: Annotated[str, StringConstraints(pattern=EMAIL_CODE_PATTERN)]


class DesktopSignInResponse(BaseModel):
    """A finished sign-in the desktop app stores as its session cookie."""

    token: str
    is_new_user: bool


class WebSignInResponse(BaseModel):
    """A finished sign-in on the web, whose session is in the response's cookie."""

    is_new_user: bool


class OAuthClientMetadataResponse(BaseModel):
    """The OAuth Client ID Metadata Document authorization servers fetch.

    Shape is fixed by draft-ietf-oauth-client-id-metadata-document-00 §4.1;
    ``client_id`` MUST equal this document's own URL and
    ``token_endpoint_auth_method`` MUST be ``"none"``.
    """

    client_id: str
    client_name: str
    client_uri: str
    logo_uri: str
    redirect_uris: list[str]
    grant_types: list[str]
    response_types: list[str]
    token_endpoint_auth_method: Literal["none"] = "none"


class MCPCredentialDocument(OwnedDocument):
    """A user's stored credential for one integration; every secret in it is sealed."""

    integration_id: str
    auth_type: MCPAuthType
    status: MCPCredentialStatus
    access_token: str | None = None
    refresh_token: str | None = None
    token_expires_at: datetime | None = None
    client_registration: str | None = None
    credential: str | None = None
    error_message: str | None = None
    connected_at: datetime | None = None


class MCPCredentialUpdate(BaseModel):
    """The fields a caller may set on a stored credential."""

    model_config = ConfigDict(extra="forbid")

    status: MCPCredentialStatus | None = None
    error_message: str | None = None
