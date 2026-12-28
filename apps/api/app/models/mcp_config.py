"""MCP configuration models (Pydantic)."""

from typing import Any, Literal, TypedDict

import httpx
from mcp.shared.auth import OAuthMetadata, OAuthToken, ProtectedResourceMetadata
from pydantic import BaseModel, ConfigDict

# Auth kinds a probe can report. The extra ``unknown`` (vs MCPConfig.auth_type)
# is what probing reports when the server could not be reached at all.
ProbedAuthType = Literal["none", "oauth", "bearer", "unknown"]
AuthType = Literal["none", "oauth", "bearer"]


class McpAuthChallenge(TypedDict, total=False):
    """Parsed ``WWW-Authenticate`` challenge from a 401 on the MCP endpoint.

    A ``TypedDict``, not a model (Type Safety item 6): it never crosses a
    validation boundary — ``extract_auth_challenge`` builds it field by field
    from response headers — and every key is optional because a server may send
    a bare ``WWW-Authenticate`` with none of the OAuth hints. An empty dict is
    the "no auth required" signal, so ``total=False`` is load-bearing.
    """

    raw: str
    resource_metadata: str
    scope: str
    error: str
    error_description: str


class McpProbeResult(TypedDict, total=False):
    """What probing an MCP server reports about its auth requirements.

    ``TypedDict`` because the value stays a plain dict at runtime: it is
    threaded through the integration-connection service and read with
    ``.get()`` at several call sites (see Type Safety item 13 — a model here
    would be a behaviour change, not a typing fix). ``oauth_challenge`` is
    present only on the OAuth path; ``error`` only when the probe itself failed.
    """

    requires_auth: bool
    auth_type: ProbedAuthType
    oauth_challenge: McpAuthChallenge
    error: str


class OidcTokenResponse(OAuthToken):
    """A token-endpoint response: OAuth 2.1's fields plus the OIDC id_token some servers add."""

    id_token: str | None = None


class OAuthErrorResponse(TypedDict):
    """An OAuth error body parsed per RFC 6749 Section 5.2.

    A ``TypedDict``, not a model: ``parse_oauth_error_response`` fills every key
    itself (falling back to the raw response text when the body is not JSON), so
    there is nothing left to validate.
    """

    error: str
    error_description: str | None
    error_uri: str | None
    status_code: int


class DCRClientRegistration(BaseModel):
    """The RFC 7591 registration credentials GAIA reads back from storage.

    The full registration response is persisted verbatim as JSON; only the
    credentials are consumed. A public client has no client_secret.
    """

    model_config = ConfigDict(extra="ignore")

    client_id: str
    client_secret: str | None = None


class OAuthPendingState(BaseModel):
    """The CSRF state and PKCE verifier an MCP OAuth flow parks in Redis until its callback."""

    state: str
    code_verifier: str | None = None


class OAuthStateOwner(BaseModel):
    """Who an MCP OAuth state token was minted for; the callback's only credential."""

    user_id: str
    integration_id: str


class McpGrant(BaseModel):
    """What an MCP server's callback carried: the state it answers, the code to exchange and its issuer."""

    model_config = ConfigDict(frozen=True)

    state: str
    code: str
    iss: str | None = None


class MCPUseServerConfig(TypedDict, total=False):
    """One entry under ``mcpServers`` in the config handed to ``mcp_use``.

    ``total=False`` mirrors how the config is assembled key by key: ``auth`` is a
    bearer token string, an httpx.Auth for OAuth (read per request), or ``None``
    for unauthenticated servers; ``headers`` only appears when a bearer token or
    the Composio platform key has to be injected.
    """

    url: str
    transport: str
    auth: str | httpx.Auth | None
    headers: dict[str, str]


class McpToolProvenance(BaseModel):
    """The integration the MCP client stamps on every tool it converts (tool.metadata)."""

    model_config = ConfigDict(extra="ignore")

    integration_id: str | None = None


class MCPUseConfig(TypedDict):
    """The ``mcp_use`` client config: server entries keyed by integration id."""

    mcpServers: dict[str, MCPUseServerConfig]


class McpUiResourceDetails(TypedDict):
    """An MCP App's HTML plus the content-level ``_meta.ui`` hints beside it.

    Stays a ``TypedDict``: the streaming layer in ``app/helpers/agent_helpers``
    guards this value with ``isinstance(..., dict)`` before reading it, so a
    model here would silently stop emitting ``mcp_app`` events (Type Safety
    item 13). ``csp`` and ``permissions`` are whatever the MCP server put under
    ``_meta.ui`` — the MCP Apps spec fixes neither shape, and both are forwarded
    to the client verbatim — so they stay ``Any`` (item 8).
    """

    html: str
    csp: Any
    permissions: Any


class OAuthDiscovery(BaseModel):
    """Resolved OAuth discovery result for an MCP integration.

    Wraps the RFC 8414 authorization server metadata (``as_metadata``) together
    with the resource binding, the RFC 9728 Protected Resource Metadata (``prm``,
    present only on the RFC 9728 path) and the WWW-Authenticate challenge scope
    (``initial_scope``).
    """

    as_metadata: OAuthMetadata
    resource: str
    initial_scope: str | None = None
    prm: ProtectedResourceMetadata | None = None

    @property
    def scopes_supported(self) -> list[str]:
        """Scopes advertised by the resource (RFC 9728) or auth server (RFC 8414)."""
        if self.prm and self.prm.scopes_supported:
            return self.prm.scopes_supported
        return self.as_metadata.scopes_supported or []


class MCPConfig(BaseModel):
    """Configuration for MCP (Model Context Protocol) integration."""

    server_url: str
    # Canonical dedup key (helpers.dedup_server_url_key): scheme/host lowercased, fragment
    # dropped, trailing slash stripped, while server_url keeps the exact path (servers differ
    # on /mcp vs /mcp/). Unique per creator (partial index, custom source only); absent on legacy docs until backfilled.
    server_url_normalized: str | None = None
    requires_auth: bool = False
    auth_type: AuthType | None = None
    transport: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    client_id_env: str | None = None
    client_secret_env: str | None = None
    oauth_scopes: list[str] | None = None
    oauth_metadata: dict[str, str] | None = None


class ComposioConfig(BaseModel):
    """Configuration for Composio integration."""

    # GAIA Cloud's auth config in its own Composio project; None for instance toolkits.
    auth_config_id: str | None
    toolkit: str
    toolkit_version: str | None = None


class SubAgentConfig(BaseModel):
    """Configuration for sub-agent metadata."""

    has_subagent: bool = False
    agent_name: str
    tool_space: str
    domain: str
    capabilities: str
    use_cases: str
    system_prompt: str
    use_direct_tools: bool = False
    disable_retrieve_tools: bool = False
    specific_tools: list[str] | None = None
    # Toolkit tools to drop from this provider's space: neither bound nor
    # retrievable/indexed. Use to retire a stock Composio tool that a custom
    # tool supersedes (e.g. GMAIL_FETCH_EMAILS -> GMAIL_FETCH_MESSAGES).
    exclude_tools: list[str] | None = None
    # Most-used tools available from the first step without a retrieve_tools round
    # trip. Internal names bind into the initial set; integration (ALLCAPS) names
    # preload as schema docs and run via execute — never bound.
    auto_bind_tools: list[str] | None = None
    # Local/general tools to bind into this subagent's initial set AND its
    # spawned chunk-reader children (e.g. query_json/grep for an offloading
    # subagent) — unlike auto_bind_tools, which is provider tools, parent-only.
    extra_initial_tools: list[str] | None = None
    memory_prompt: str | None = None
    # When False, finish_task is omitted and the subagent must terminate
    # naturally with an AIMessage, which complete_message captures directly.
    # Use False for read-only/answer-only subagents (e.g. doc fetchers).
    include_finish_task: bool = True


class VariableExtraction(BaseModel):
    """Configuration for a single variable to extract from a tool response."""

    name: str  # Variable name (e.g., "username", "user_id", "email")
    field_path: str  # Dot-notation path to extract (e.g., "data.username")


class ToolMetadataConfig(BaseModel):
    """Configuration for one tool and its variables to extract."""

    tool: str  # Tool to call (e.g., "TWITTER_USER_LOOKUP_ME")
    variables: list[VariableExtraction]  # Variables to extract from this tool's response


class ProviderMetadataConfig(BaseModel):
    """Configuration for fetching provider-specific user metadata.

    Supports multiple tools, each with multiple variables to extract.

    Example:
        metadata_config=ProviderMetadataConfig(
            tools=[
                ToolMetadataConfig(
                    tool="TWITTER_USER_LOOKUP_ME",
                    variables=[
                        VariableExtraction(name="username", field_path="data.username"),
                        VariableExtraction(name="user_id", field_path="data.id"),
                    ],
                ),
            ],
            label_template="@{username}",
        )
    """

    tools: list[ToolMetadataConfig]  # List of tools to call and variables to extract
    # str.format over the extracted variables: how one connected account is named
    # to the user and the model ("work@x.com", "@handle", "dhruv @ Acme").
    label_template: str
