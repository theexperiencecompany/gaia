"""
MCP and Integration Constants.

Centralized constants for MCP services.
"""

from collections.abc import Mapping
from typing import Final

# The one backend callback every MCP provider OAuth flow redirects back to.
# Defined here so the redirect URI, its OAuth client metadata, and the
# entitlement allowlist all name the same path.
MCP_OAUTH_CALLBACK_PATH = "/api/v1/mcp/oauth/callback"
# Ties an OAuth flow opened from a chat app's connect link to the browser that opened it.
MCP_OAUTH_BROWSER_COOKIE = "gaia_mcp_oauth"
# The browser binding nonce: 256 bits, unguessable.
OAUTH_BROWSER_NONCE_BYTES = 32

# Host of Composio's hosted MCP gateway. These servers authenticate the calling
# platform via an `x-api-key` header (GAIA's COMPOSIO_KEY) rather than per-user
# OAuth/bearer, so requests without that header are rejected with a bare 401.
COMPOSIO_MCP_HOST = "backend.composio.dev"

# Production's hosted MCP server id per catalog integration. A server id belongs to one
# Composio project (any other project's key answers 401), so another project maps its own
# in COMPOSIO_MCP_SERVER_OVERRIDES. Proven by tests/composio/test_catalog_mcp_servers_live.py.
COMPOSIO_MCP_SERVER_IDS: Final[Mapping[str, str]] = {
    "hackernews": "0f5b8d43-4e16-4919-8788-b462f1089b91",
    "yelp": "8e1efded-6b08-4346-a657-92d0b94399e5",
}

# Max distinct scopes to drop across re-authorization retries when an auth
# server rejects scopes with `invalid_scope`. Bounds the retry loop for servers
# that advertise scopes in their metadata they will not actually grant.
MAX_OAUTH_INVALID_SCOPE_DROPS = 5

# Branding sent during Dynamic Client Registration (RFC 7591) — third-party MCP
# auth servers render these on the consent screen the user sees when authorizing.
# Paths are resolved against the frontend URL at registration time.
GAIA_OAUTH_CLIENT_NAME = "GAIA"
GAIA_OAUTH_LOGO_PATH = "/android-chrome-512x512.png"
GAIA_OAUTH_TOS_PATH = "/terms"
GAIA_OAUTH_PRIVACY_PATH = "/privacy"

# What the model sees when a tool call succeeds but carries no content items —
# legal in MCP for void actions (a delete, a set-state). An empty ToolMessage
# tells the model nothing and some providers reject it outright.
EMPTY_TOOL_RESULT = "(tool succeeded with no content)"
# Beyond MAX_MEDIA_BLOCKS_PER_TOOL_RESULT images, further ones are not decoded.
# Emitted once per result, not once per dropped image.
MCP_MEDIA_DROPPED_NOTICE = (
    "[{count} more image(s) omitted: this result returned more images than can be inlined.]"
)
# A content item that is neither text nor an inlinable image (audio, a binary
# resource). Its pydantic repr must never be what the model sees.
MCP_UNSUPPORTED_CONTENT_NOTICE = "[{kind} omitted: this result type cannot be shown as text.]"

# An MCP tool named like one of GAIA's own tools (Dodo's "execute") is renamed
# <source>_<name>; bounded by the providers' function-name limit (OpenAI: 64).
MCP_TOOL_NAME_MAX_CHARS = 64
MCP_TOOL_NAME_SEPARATOR = "_"
# The <source> part when the integration's name has no ASCII letters or digits.
MCP_UNNAMED_SOURCE_PREFIX = "mcp"
# A failed tool call's log line keeps this much of the error: enough to name the fault, not a payload echo.
MCP_TOOL_FAILURE_LOG_MAX_CHARS = 300
# Leads a renamed tool's description: the server's docs, results and other tools
# still use its own name, and the model must map that name to the renamed one.
MCP_RENAMED_TOOL_NOTE = (
    "Note: this tool is called {original} on its own server, so its docs, results and "
    "other tools may refer to it as {original}. Here it is named {renamed}; always call "
    "it as {renamed}.\n\n"
)


# activate_integration preloads every schema of an MCP exposing at most this many
# tools; above it only the configured startup tools, the rest via retrieve_tools.
#: Why an integration reads signed out once its server rejected the grant for good.
MCP_GRANT_REJECTED_REASON = "The server rejected the saved sign-in; sign in again to reconnect."
MCP_PRELOAD_ALL_MAX = 10
# Names listed in the activation reply beyond the bound/preloaded subset, so the
# agent can call execute/retrieve by exact name without a discovery round-trip.
ACTIVATION_TOOL_INDEX_MAX = 50
# One of those tools with its args on a line. Longer ones (a nested Notion block) show their name alone.
TOOL_SIGNATURE_MAX_CHARS = 160
# resolve_tool_owner connects at most this many of the user's connected MCPs that have
# no stored tool list (master's disconnect wiped them) when a tool name is unknown.
MCP_UNLISTED_CONNECT_MAX = 3
# The post-OAuth connect (handshake, tools/list, conversion) is given this long before it is failed.
MCP_TOOLS_SETUP_TIMEOUT_SECONDS = 120
# One OAuth grant (user + integration) is refreshed or deleted by one holder at a time,
# across replicas; the lease covers a refresh's 30s token-endpoint timeout.
MCP_OAUTH_GRANT_LOCK_PREFIX = "mcp:oauth_grant_lock:"
MCP_OAUTH_GRANT_LOCK_LEASE_SECONDS = 40.0
MCP_OAUTH_GRANT_LOCK_ACQUIRE_TIMEOUT_SECONDS = 45.0
MCP_OAUTH_GRANT_LOCK_RENEW_SECONDS = 10.0
MCP_OAUTH_GRANT_LOCK_MAX_HOLD_SECONDS = 90.0
# The renewal cron refreshes a grant whose access token expires within this many days.
MCP_REFRESH_AHEAD_DAYS = 1
# Named from the constant the hourly job enqueues one renewal per grant by.
RENEW_MCP_GRANT_TASK = "renew_mcp_grant"
# Skills a user saved for a custom MCP are keyed by this agent name plus its id.
CUSTOM_MCP_AGENT_NAME_PREFIX = "custom_mcp_"

# Keys MCPClient stamps on every converted tool's metadata: the integration it came
# from and its name on its own server, before any GAIA-side collision rename. The
# HIL tool key (app/services/hil/tool_key.py) is built from both.
MCP_INTEGRATION_ID_METADATA_KEY = "integration_id"
MCP_SERVER_NAME_METADATA_KEY = "mcp_server_name"
